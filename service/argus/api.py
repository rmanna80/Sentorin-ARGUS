"""Loopback API and WebSocket for the ARGUS UI.

Bound to 127.0.0.1 only. Every /api and /ws request must carry the launch token; the Host
header and (for browsers) the exact Origin are validated to block cross-site and DNS-rebinding
access. Request and message sizes are capped. No telemetry, remote inference or uploads:
this process opens no outbound connection on its own (the one exception is the operator's explicit
send of an interview record to NEXUS: see nexus_link.py).
"""
from __future__ import annotations
import asyncio
import contextlib
import hmac
import json
import os
import secrets
import struct
import sys
import time
from pathlib import Path
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from . import __version__, nexus_link, protocol, reports, v01
from .accounts import AccountError, AccountStore
from .adapters import simulator
from .adapters.ingest import FaceWorker
from .conditioning.audio import transcriber_status
from .features import FEATURES
from .reasons import REASONS
from .session import Engine, EngineError
from .storage import HistoryStore, HistoryUnavailable, compare_sessions, default_key_provider
from .timebase import Clock

MAX_BODY = 4 * 1024 * 1024          # imports and templates
MAX_WS_MESSAGE = 256 * 1024
MAX_FRAME = 200_000                 # one JPEG
TICK_S, PUSH_S = 0.05, 0.2
DEFAULT_SETTINGS = {"retention_days": 0, "export_include_samples": True, "high_contrast": False, "reduced_motion": False,
                    "ui_scale": 100, "default_template": "standard", "show_technical": False}


def default_data_dir() -> Path:
    if os.environ.get("ARGUS_DATA_DIR"):
        return Path(os.environ["ARGUS_DATA_DIR"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ARGUS"
    return Path.home() / ".local" / "share" / "argus"


class Settings:
    def __init__(self, path: Path | None):
        self.path = path
        self.values = dict(DEFAULT_SETTINGS)
        if path and path.exists():
            try:
                self.update(json.loads(path.read_text("utf-8")), save=False)
            except Exception:
                pass

    def update(self, data: dict, save: bool = True):
        for k, default in DEFAULT_SETTINGS.items():
            if k in data and type(data[k]) is type(default):
                self.values[k] = data[k]
        self.values["retention_days"] = max(0, min(3650, self.values["retention_days"]))
        self.values["ui_scale"] = max(80, min(200, self.values["ui_scale"]))
        if save and self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.values, indent=2), "utf-8")


def create_app(*, port: int = 8765, token: str | None = None, data_dir: Path | None = None, ui_dir: Path | None = None,
               extra_origins: tuple[str, ...] = (), clock: Clock | None = None, key_provider="default",
               run_loop: bool = True, scrypt_n: int = 2 ** 15) -> FastAPI:
    token = token or secrets.token_urlsafe(32)
    data_dir = data_dir or default_data_dir()
    clock = clock or Clock()
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}", "tauri://localhost", "http://tauri.localhost",
               "https://tauri.localhost", *extra_origins}
    face = FaceWorker(clock)
    engine = Engine(clock, temp_root=data_dir / "tmp", face_worker=face)
    templates = protocol.TemplateStore(data_dir / "templates")
    settings = Settings(data_dir / "settings.json")
    provider = default_key_provider(data_dir) if key_provider == "default" else key_provider
    accounts = AccountStore(data_dir / "accounts.json", scrypt_n)
    history = HistoryStore(data_dir / "history.db", provider, locked=accounts.enabled)
    perf = {"tick_ms_max": 0.0, "tick_ms_avg": 0.0, "ticks": 0, "started": time.time()}
    clients: set[WebSocket] = set()
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.state.engine, app.state.token, app.state.history, app.state.face, app.state.accounts = engine, token, history, face, accounts
    csp = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
           f"connect-src 'self' ws://127.0.0.1:{port} ws://localhost:{port}; media-src 'self' blob:; worker-src 'self' blob:; "
           "font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
    sec_headers = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
                   "Referrer-Policy": "no-referrer", "Content-Security-Policy": csp,
                   "Permissions-Policy": "camera=(self), microphone=(self), geolocation=(), serial=()"}

    def authorized(value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(value.encode(), f"Bearer {token}".encode())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        def deny(code, msg):
            return JSONResponse({"error": {"code": "forbidden", "message": msg}}, code, headers=sec_headers)
        if request.headers.get("host") not in hosts:
            return deny(403, "Unexpected host.")
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return deny(403, "Unexpected origin.")
        if request.url.path.startswith("/api/"):
            if request.method == "OPTIONS":
                resp = Response(status_code=204)
            else:
                if not authorized(request.headers.get("authorization")):
                    return deny(401, "Missing or invalid session token.")
                if request.method in ("POST", "PUT", "DELETE"):
                    length = request.headers.get("content-length")
                    if length is None and request.method != "DELETE":
                        return deny(411, "Content-Length required.")
                    if length and int(length) > MAX_BODY:
                        return deny(413, "Request too large.")
                    if length and int(length) > 0 and not request.headers.get("content-type", "").startswith("application/json"):
                        return deny(415, "Only application/json is accepted.")
                resp = await call_next(request)
            if origin in origins:                       # the Tauri webview and dev server are separate origins
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Headers"] = "authorization, content-type"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE"
                resp.headers["Access-Control-Expose-Headers"] = "content-disposition"
                resp.headers["Vary"] = "Origin"
        else:
            if request.method not in ("GET", "HEAD"):
                return deny(405, "Method not allowed.")
            resp = await call_next(request)
        for k, v in sec_headers.items():
            resp.headers.setdefault(k, v)
        return resp

    @app.exception_handler(EngineError)
    async def engine_error(_, exc: EngineError):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, 409)

    @app.exception_handler(AccountError)
    async def account_error(_, exc: AccountError):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, exc.status)

    def need(permission: str | None = None):
        """Shared installations: the signed-in person must hold the permission. A lapsed sign-in locks history again."""
        if accounts.enabled and accounts.current() is None and history.available:
            history.lock()
            if engine.s is not None and engine.s.mode == "history":
                engine.discard()
        accounts.require(permission)

    @app.exception_handler(HistoryUnavailable)
    async def history_error(_, exc):
        return JSONResponse({"error": {"code": "history_unavailable", "message": str(exc)}}, 409)

    def bad(msg, code="invalid", status=400):
        return JSONResponse({"error": {"code": code, "message": msg}}, status)

    async def body(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise ValueError("too large")
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        return data

    def info() -> dict:
        if accounts.enabled and accounts.current() is None and history.available:
            history.lock()
        return {"version": __version__, "port": port, "storage": history.status(), "accounts": accounts.public(),
                "transcriber": transcriber_status(),
                "face": {"available": face.available(), "error": face.error},
                "scenarios": simulator.SCENARIOS, "settings": settings.values,
                "boundaries": "Observable measurements only. No truth score, suspicion ranking or automatic recommendation."}

    # ---------------------------------------------------------------- state & reference data
    @app.get("/api/state")
    async def state():
        return {"snapshot": engine.snapshot(), "service": info()}

    @app.get("/api/reference")
    async def reference():
        return {"features": {k: f.public() for k, f in FEATURES.items()}, "reasons": REASONS}

    @app.get("/api/diagnostics")
    async def diagnostics():
        lat = sorted(face.latency_ms)
        return {"service": info(), "python": sys.version.split()[0], "platform": sys.platform,
                "uptime_s": round(time.time() - perf["started"]), "tick": {k: round(v, 3) if isinstance(v, float) else v for k, v in perf.items() if k != "started"},
                "face_latency_ms": {"median": lat[len(lat) // 2], "max": lat[-1]} if lat else None, "face_frames_dropped": face.dropped,
                "channels": engine.channel_status() if engine.s and engine.s.static_doc is None else {},
                "ws_clients": len(clients), "data_dir": str(data_dir)}

    @app.get("/api/settings")
    async def get_settings():
        return settings.values

    @app.put("/api/settings")
    async def put_settings(request: Request):
        settings.update(await body(request))
        return settings.values

    # ---------------------------------------------------------------- templates
    @app.get("/api/templates")
    async def list_templates():
        return {"templates": templates.list()}

    @app.get("/api/templates/{tid}")
    async def get_template(tid: str):
        try:
            t = templates.get(tid)
        except (KeyError, ValueError):
            return bad("No such template.", "not_found", 404)
        return {"template": t.to_json(), "summary": t.summary(), "builtin": tid in protocol.BUILTINS}

    @app.post("/api/templates/validate")
    async def validate(request: Request):
        try:
            t = protocol.validate_template(await body(request))
            return {"valid": True, "summary": t.summary(), "preview": protocol.resolve(t, t.seed or 1)}
        except ValueError as exc:
            return {"valid": False, "error": str(exc)}

    @app.post("/api/templates")
    async def save_template(request: Request):
        try:
            t = templates.save(await body(request))
        except ValueError as exc:
            return bad(str(exc))
        return {"summary": t.summary()}

    @app.delete("/api/templates/{tid}")
    async def delete_template(tid: str):
        try:
            templates.delete(tid)
        except ValueError as exc:
            return bad(str(exc))
        return {"ok": True}

    # ---------------------------------------------------------------- session
    @app.post("/api/session")
    async def create(request: Request):
        d = await body(request)
        try:
            t = protocol.validate_template(d["template"]) if isinstance(d.get("template"), dict) else templates.get(str(d.get("template_id", "")))
        except (KeyError, ValueError) as exc:
            return bad(f"Template problem: {exc}")
        seed = d.get("seed") if isinstance(d.get("seed"), int) else None
        try:
            return engine.create_session(str(d.get("mode")), t, str(d.get("scenario") or "clean"),
                                         str(d["pseudonym"]) if d.get("pseudonym") else None, seed,
                                         d.get("case_reference") if isinstance(d.get("case_reference"), dict) else None)
        except ValueError as exc:
            return bad(str(exc))

    @app.post("/api/session/{action}")
    async def act(action: str, request: Request):
        d = await body(request)
        if action == "consent-open":
            engine.open_consent()
        elif action == "consent":
            engine.set_consent(d.get("agree") is True, [str(c) for c in d.get("channels", [])][:3],
                               d.get("transcription") is True, d.get("persistence") is True, d.get("case_record") is True)
        elif action == "begin":
            engine.begin()
        elif action == "pause":
            engine.pause(str(d.get("reason", "user")))
        elif action == "resume":
            engine.resume()
        elif action == "skip":
            engine.skip()
        elif action == "end":
            engine.end()
        elif action == "respond":
            engine.respond(str(d.get("answer", "")))
        elif action == "annotate":
            engine.annotate(str(d.get("text", "")))
        elif action == "operator_voice":
            engine.operator_voice(d.get("on") is True)
        elif action == "baseline":
            engine.baseline_decision(str(d.get("action")), [str(c) for c in d.get("channels") or []] or None,
                                     d.get("seconds") if isinstance(d.get("seconds"), (int, float)) else None)
        elif action == "withdraw":
            engine.withdraw()
        elif action == "discard":
            engine.discard()
        else:
            return bad("Unknown action.", "not_found", 404)
        return engine.snapshot()

    # ---------------------------------------------------------------- devices (after consent only)
    @app.get("/api/devices/{channel}/discover")
    async def discover(channel: str):
        return {"devices": engine.discover(channel)}

    @app.post("/api/devices/{channel}/{op}")
    async def device(channel: str, op: str, request: Request):
        d = await body(request)
        if op == "start":
            cfg = {k: d[k] for k in ("port", "label", "width", "height", "frame_rate", "sample_rate_hz") if k in d and isinstance(d[k], (str, int, float))}
            result = engine.start_channel(channel, **cfg)
            return {"result": result, "snapshot": engine.snapshot()}
        if op == "stop":
            engine.stop_channel(channel)
        elif op == "lost":
            engine.channel_lost(channel, str(d.get("reason", "")), str(d.get("detail", "")))
        else:
            return bad("Unknown operation.", "not_found", 404)
        return {"snapshot": engine.snapshot()}

    # ---------------------------------------------------------------- review, export, import
    @app.get("/api/document")
    async def document():
        return engine.document()

    @app.get("/api/export/{kind}")
    async def export(kind: str):
        need("export")
        if kind == "interview-record":
            record, err = interview_record_or_error()
            if err:
                return err
            return Response(nexus_link.to_json(record).encode("utf-8"), media_type="application/json", headers={
                "Content-Disposition": f'attachment; filename="{reports.filename(engine.document(), "interview-record.json")}"'})
        doc = engine.document()
        make = {"json": lambda: (reports.to_json(doc, settings.values["export_include_samples"]), "application/json", "json"),
                "csv": lambda: (reports.to_event_csv(doc), "text/csv", "csv"),
                "csv-v01": lambda: (reports.to_v01_csv(doc), "text/csv", "v01.csv"),
                "html": lambda: (reports.to_html(doc), "text/html", "html"),
                "pdf": lambda: (reports.to_pdf(doc), "application/pdf", "pdf")}.get(kind)
        if make is None:
            return bad("Unknown export.", "not_found", 404)
        content, mime, ext = make()
        if engine.s is None:                      # withdrawn while the export was being built
            return bad("The session was withdrawn.", "withdrawn", 409)
        return Response(content if isinstance(content, bytes) else content.encode("utf-8"), media_type=mime,
                        headers={"Content-Disposition": f'attachment; filename="{reports.filename(doc, ext)}"'})

    def interview_record_or_error():
        if engine.state not in ("review", "saved"):
            return None, bad("Finish the session first: an interview record describes a completed session.", "bad_state", 409)
        try:
            return nexus_link.interview_record(engine.document()), None
        except nexus_link.NotConsented as exc:
            return None, bad(str(exc), "no_consent", 409)

    @app.get("/api/nexus/preview")
    async def nexus_preview():
        """Exactly what Send would transmit, so the operator can read it first."""
        need("export")
        record, err = interview_record_or_error()
        return err or record

    @app.post("/api/nexus/send")
    async def nexus_send(request: Request):
        """One record, to the address the operator typed, because the operator pressed Send. The NEXUS password is
        used for one sign-in and is never logged, stored or echoed."""
        need("export")
        d = await body(request)
        record, err = interview_record_or_error()
        if err:
            return err
        if d.get("confirm") is not True:
            return bad("Confirm that this record should be sent.", "not_confirmed")
        doc = engine.document()
        try:
            out = await asyncio.to_thread(
                nexus_link.send, record, base_url=str(d.get("address") or ""), email=str(d.get("email") or "")[:254],
                password=str(d.get("password") or "")[:1024], mfa_code=str(d.get("mfa_code") or "")[:8],
                case_id=str(d.get("case_id") or "")[:64], filename=reports.filename(doc, "interview-record.json"),
                acquired_by=str(d.get("acquired_by") or "")[:120])
        except nexus_link.SendError as exc:
            return bad(str(exc), exc.code, 502 if exc.code == "nexus_unreachable" else 400)
        return out

    @app.post("/api/import")
    async def import_report(request: Request):
        try:
            data = await body(request)
            if v01.is_v01(data):
                doc = v01.import_v01(data)
            elif data.get("schema") == "argus.session" and isinstance(data.get("events"), list) and isinstance(data.get("session"), dict):
                if data.get("schema_version") not in (2,):
                    return bad("This report was written by a different version of ARGUS and cannot be read.")
                doc = {**data, "session": {**data["session"], "source_mode": "imported", "imported_from": data["session"].get("source_mode")}}
            elif data.get("schema") == "argus.template":
                return bad("That file is a session template. Import it from the Session builder.")
            else:
                return bad("Not an ARGUS report.")
        except ValueError as exc:
            return bad(f"Could not read the report: {exc}")
        engine.open_document(doc, "imported")
        return engine.snapshot()

    # ---------------------------------------------------------------- history
    @app.get("/api/history")
    async def history_list(q: str = "", simulated: bool = False):
        need("view")
        return {"sessions": history.list(q[:80], simulated), "storage": history.status()}

    @app.post("/api/history")
    async def history_save():
        need("view")
        engine._need("review")
        if engine.s.static_doc is not None:
            return bad("Only a session recorded here can be saved.")
        try:
            sid = history.save(engine.document())
        except PermissionError as exc:
            return bad(str(exc), "not_consented", 409)
        engine.mark_saved(sid)
        if settings.values["retention_days"]:
            history.purge_older_than(settings.values["retention_days"])
        return {"id": sid, "snapshot": engine.snapshot()}

    @app.post("/api/history/compare")
    async def history_compare(request: Request):
        need("view")
        d = await body(request)
        try:
            return compare_sessions(history.get(str(d.get("a"))), history.get(str(d.get("b"))))
        except KeyError:
            return bad("No such saved session.", "not_found", 404)

    @app.post("/api/history/purge")
    async def history_purge(request: Request):
        need("delete")
        d = await body(request)
        days = d.get("days")
        return {"deleted": history.purge_older_than(days if isinstance(days, int) else settings.values["retention_days"])}

    @app.post("/api/history/{sid}/open")
    async def history_open(sid: str):
        need("view")
        try:
            doc = history.get(sid)
        except KeyError:
            return bad("No such saved session.", "not_found", 404)
        engine.open_document(doc, "history")
        return engine.snapshot()

    @app.delete("/api/history/{sid}")
    async def history_delete(sid: str):
        need("delete")
        return {"deleted": history.delete(sid)}

    # ---------------------------------------------------------------- shared-installation sign-in
    @app.get("/api/accounts")
    async def accounts_get():
        return accounts.public()

    @app.post("/api/accounts/{op}")
    async def accounts_post(op: str, request: Request):
        d = await body(request)
        name, phrase = str(d.get("name", "")).strip(), str(d.get("passphrase", ""))
        if op == "enable":
            if not history.available or provider is None:
                return bad("Saved history must be available before shared sign-in can be turned on.", "history_unavailable", 409)
            accounts.enable(name, phrase, history.key)
            provider.forget()                        # from now on the key exists only wrapped under account passphrases
            history.locked = True
        elif op == "login":
            history.unlock(accounts.login(name, phrase))
        elif op == "logout":
            accounts.logout()
            if accounts.enabled:
                history.lock()
                if engine.s is not None and engine.s.mode == "history":
                    engine.discard()
        elif op == "users":
            need("manage")
            accounts.add_user(name, phrase, [str(x) for x in d.get("permissions", [])], history.key)
        elif op == "disable":
            need("manage")
            key = accounts.disable(phrase)
            provider.store(key)                      # back under operating-system protection
            history.locked = False
            history.unlock(key)
        else:
            return bad("Unknown operation.", "not_found", 404)
        return {"accounts": accounts.public(), "storage": history.status()}

    @app.delete("/api/accounts/users/{name}")
    async def accounts_delete(name: str):
        accounts.remove_user(name)
        if accounts.current() is None:
            history.lock()
        return {"accounts": accounts.public(), "storage": history.status()}

    # ---------------------------------------------------------------- websocket
    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        if sock.headers.get("host") not in hosts or sock.headers.get("origin") not in origins:
            await sock.close(code=1008)
            return
        await sock.accept()
        try:
            first = await asyncio.wait_for(sock.receive_text(), timeout=5)
            msg = json.loads(first)
            if msg.get("type") != "auth" or not authorized(f"Bearer {msg.get('token')}"):
                raise ValueError
        except Exception:
            await sock.close(code=1008)
            return
        sock.state.cursor, sock.state.key = 0, None
        sock.state.overlay, sock.state.overlay_seq = False, -1
        clients.add(sock)
        try:
            while True:
                m = await sock.receive()
                if m["type"] == "websocket.disconnect":
                    break
                if m.get("bytes") is not None:
                    data = m["bytes"]
                    if 16 < len(data) <= MAX_FRAME + 8:
                        engine.ingest_frame(data[8:], struct.unpack("<d", data[:8])[0])
                elif m.get("text") is not None and len(m["text"]) <= 65536:
                    try:
                        j = json.loads(m["text"])
                        if j.get("type") == "audio" and isinstance(j.get("blocks"), list) and len(j["blocks"]) <= 64:
                            engine.ingest_audio(j["blocks"], j.get("sr") if isinstance(j.get("sr"), (int, float)) else None)
                        elif j.get("type") == "overlay":
                            sock.state.overlay = j.get("on") is True       # the operator's camera preview is on screen
                        elif j.get("type") == "hidden":
                            if engine.state in ("quiet_baseline", "speaking_baseline", "tasks", "recovery", "baseline_review", "device_check"):
                                engine.pause("hidden")
                    except (ValueError, KeyError, TypeError, EngineError):
                        pass
        except WebSocketDisconnect:
            pass
        finally:
            clients.discard(sock)

    async def loop():
        last_push, faults = 0.0, 0
        while True:
            t0 = time.perf_counter()
            try:
                engine.tick()
                faults = 0
            except Exception as exc:                      # keep the service alive; surface the fault
                faults += 1
                if engine.s is not None and faults >= 3:  # three in a row: stop cleanly instead of limping on
                    try:
                        engine.fail(type(exc).__name__)
                    except EngineError:
                        pass
            ms = 1000 * (time.perf_counter() - t0)
            perf["ticks"] += 1
            perf["tick_ms_max"] = max(perf["tick_ms_max"], ms)
            perf["tick_ms_avg"] += (ms - perf["tick_ms_avg"]) / min(perf["ticks"], 500)
            ov = face.overlay if (engine.s is not None and engine.s.mode == "live" and "camera" in engine.adapters) else None
            for c in list(clients):                       # face contours go only to windows showing the preview, as they arrive
                if c.state.overlay and ov is not None and ov["seq"] != c.state.overlay_seq:
                    c.state.overlay_seq = ov["seq"]
                    try:
                        await c.send_text(json.dumps({"type": "face", **ov}))
                    except Exception:
                        clients.discard(c)
            now = time.perf_counter()
            if now - last_push >= PUSH_S and clients:
                last_push = now
                snap = engine.snapshot()
                key = (engine.generation, engine.s.id if engine.s else None, engine.origin)
                for c in list(clients):
                    reset = c.state.key != key or (engine.s is not None and c.state.cursor > len(engine.s.samples))
                    if reset:
                        c.state.cursor, c.state.key = 0, key
                    total, rows = engine.samples_since(c.state.cursor)
                    c.state.cursor = total
                    try:
                        await c.send_text(json.dumps({"type": "tick", "snapshot": snap, "samples": rows, "reset": reset}))
                    except Exception:
                        clients.discard(c)
            await asyncio.sleep(TICK_S)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(loop()) if run_loop else None
        try:
            yield
        finally:
            if task:
                task.cancel()
            if engine.s is not None and engine.s.mode == "live" and engine.state not in ("review", "saved"):
                engine.withdraw()                      # closing the app mid-capture releases devices and keeps nothing
            face.shutdown()

    app.router.lifespan_context = lifespan

    # ---------------------------------------------------------------- static UI
    ui = ui_dir or Path(__file__).resolve().parents[2] / "ui" / "dist"

    @app.get("/{path:path}")
    async def static(path: str):
        if path.startswith(("api/", "ws")):
            return bad("Not found.", "not_found", 404)
        target = (ui / path).resolve() if path else ui / "index.html"
        if not str(target).startswith(str(ui.resolve())) or not target.is_file():
            target = ui / "index.html"
        if not target.is_file():
            return Response("ARGUS service is running, but the UI has not been built (ui/dist is missing). "
                            "Run scripts\\Setup.ps1 or `npm run build` in ui/.", media_type="text/plain", status_code=503)
        return FileResponse(target)

    return app
