"""Smoke test for a built ARGUS service (frozen or source). Used by the release checklist.

    python scripts/smoke_service.py --exe build/service/argus-service/argus-service[.exe] --ui ui/dist
    python scripts/smoke_service.py --python                (runs `python -m argus` from service/)

Checks: starts on loopback and announces readiness, serves the UI, refuses unauthenticated calls, runs the
35-second demo to a PDF, and (with --face) runs the bundled face model on a sample image over the socket.
"""
import argparse, asyncio, json, os, socket, struct, subprocess, sys, time, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "smoke-token-0123456789abcdef"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe")
    ap.add_argument("--python", action="store_true")
    ap.add_argument("--ui", default=str(ROOT / "ui" / "dist"))
    ap.add_argument("--face", action="store_true", help="also check the face model (needs matplotlib's sample image and `websockets`)")
    a = ap.parse_args()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cmd = [a.exe] if a.exe else [sys.executable, "-m", "argus"]
    env = {**os.environ, "ARGUS_TOKEN": TOKEN, "ARGUS_DATA_DIR": str(ROOT / "build" / "smoke-data")}
    if not a.exe:
        env["PYTHONPATH"] = str(ROOT / "service")
    proc = subprocess.Popen(cmd + ["--port", str(port), "--no-browser", "--ui-dir", a.ui], env=env, stdout=subprocess.PIPE, text=True)
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(path, body=None, token=TOKEN, raw=False):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            data = opener.open(req, timeout=20).read()
            return data if raw else json.loads(data)
        except urllib.error.HTTPError as e:
            return {"status": e.code}
    try:
        t0 = time.time()
        ready = json.loads(proc.stdout.readline())
        assert ready.get("argus") == "ready", ready
        print(f"ok  started in {time.time() - t0:.1f} s on port {port}")
        assert b"<title>ARGUS" in call("/", raw=True), "UI not served"
        assert call("/api/state", token="wrong") == {"status": 401}
        st = call("/api/state")
        print(f"ok  UI served, token enforced, version {st['service']['version']}, face model available: {st['service']['face']['available']}")
        call("/api/session", {"mode": "demo", "template_id": "demo-short", "seed": 1})
        call("/api/session/begin", {})
        end = time.time() + 50
        while time.time() < end and call("/api/state")["snapshot"]["state"] != "review":
            time.sleep(0.5)
        doc = call("/api/document")
        assert len(doc.get("events", [])) == 6 and doc["session"]["simulated"] is True, ("demo did not complete", call("/api/state")["snapshot"]["state"], str(doc)[:300])
        pdf = call("/api/export/pdf", raw=True)
        assert pdf[:4] == b"%PDF"
        print(f"ok  demo completed: 6 events, PDF {len(pdf) // 1024} kB")
        call("/api/session/discard", {})
        if a.face:
            import matplotlib, websockets
            jpeg = (Path(matplotlib.get_data_path()) / "sample_data" / "grace_hopper.jpg").read_bytes()
            call("/api/session", {"mode": "live", "template_id": "practice"})
            call("/api/session/consent-open", {})
            call("/api/session/consent", {"agree": True, "channels": ["camera"]})
            call("/api/devices/camera/start", {})

            async def frames():
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws", origin=base, max_size=None) as ws:
                    await ws.send(json.dumps({"type": "auth", "token": TOKEN}))
                    for i in range(45):
                        await ws.send(struct.pack("<d", i * 66.0) + jpeg)
                        await asyncio.sleep(0.066)
            asyncio.run(frames())
            snap = call("/api/state")["snapshot"]
            eye = snap["latest"].get("eye_opening", {})
            assert snap["channels"]["camera"]["status"] == "ok" and eye.get("value"), snap["channels"]["camera"]
            print(f"ok  face model ran in this build: eye opening {eye['value']:.3f} on the sample image")
            call("/api/session/withdraw", {})
            assert call("/api/state")["snapshot"]["session"] is None
        print("SMOKE TEST PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
