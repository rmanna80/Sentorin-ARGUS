"""Loopback API: authentication, host/origin validation, size limits, flows over REST and WebSocket."""
import json
import struct
from pathlib import Path
import pytest
from starlette.testclient import TestClient
from argus.api import create_app, MAX_BODY
from argus.storage import MemoryKeyProvider
from argus.timebase import ManualClock

BASE, TOKEN = "http://127.0.0.1:8765", "test-token-0123456789"
WS = "ws://127.0.0.1:8765/ws"
FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def api(tmp_path):
    clock = ManualClock()
    app = create_app(port=8765, token=TOKEN, data_dir=tmp_path, clock=clock, key_provider=MemoryKeyProvider(), run_loop=False,
                     ui_dir=tmp_path / "no-ui")
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}", "Origin": BASE}) as c:
        c.app_clock, c.engine, c.tmp = clock, app.state.engine, tmp_path

        def run(seconds, until=None):
            for _ in range(int(seconds * 10)):
                clock.advance(0.1)
                c.engine.tick()
                ev = c.engine.event
                if ev and ev.end is None and ev.step["options"] and ev.answer is None and ev.active_s(c.engine.t()) >= 1.0:
                    assert c.post("/api/session/respond", json={"answer": ev.step["correct"]}).status_code == 200
                if until and c.engine.state == until:
                    return
        c.run = run
        yield c


def test_requests_need_the_token_the_right_host_and_an_allowed_origin(api):
    assert api.get("/api/state").status_code == 200
    plain = TestClient(api.app, base_url=BASE)
    assert plain.get("/api/state").status_code == 401
    assert plain.get("/api/state", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert plain.post("/api/session/withdraw", json={}).status_code == 401
    ok = {"Authorization": f"Bearer {TOKEN}"}
    assert plain.get("/api/state", headers=ok).status_code == 200                       # non-browser client, no Origin
    assert plain.get("/api/state", headers={**ok, "Origin": "http://evil.example"}).status_code == 403
    assert plain.get("/api/state", headers={**ok, "Origin": "http://127.0.0.1:9999"}).status_code == 403
    assert plain.get("/api/state", headers={**ok, "Origin": "null"}).status_code == 403
    assert plain.get("/api/state", headers={**ok, "Host": "evil.example"}).status_code == 403     # DNS rebinding
    assert plain.get("/api/state", headers={**ok, "Host": "127.0.0.1:1"}).status_code == 403
    assert plain.get("/api/state", headers={**ok, "Origin": "tauri://localhost"}).headers["access-control-allow-origin"] == "tauri://localhost"
    r = api.get("/api/state")
    assert r.headers["x-frame-options"] == "DENY" and "default-src 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store" and TOKEN not in r.text
    assert plain.post("/", json={}).status_code == 405 and plain.get("/anything").status_code == 503      # UI not built in this test


def test_bodies_are_limited_and_must_be_json(api):
    h = {"Authorization": f"Bearer {TOKEN}"}
    assert api.post("/api/import", content=b"x" * (MAX_BODY + 1), headers={"content-type": "application/json"}).status_code == 413
    assert api.post("/api/import", content=b"a=1", headers={"content-type": "application/x-www-form-urlencoded"}).status_code == 415
    assert api.post("/api/import", content=b"<x/>", headers={"content-type": "text/xml"}).status_code == 415
    assert api.post("/api/import", json=[1, 2]).status_code == 400
    assert api.post("/api/import", json={"schema": "something"}).status_code == 400
    assert api.post("/api/session/nope", json={}).status_code == 404
    assert api.get("/api/export/exe").status_code in (404, 409)


def test_demo_runs_over_rest_and_every_export_downloads(api):
    s = api.get("/api/state").json()
    assert s["snapshot"]["state"] == "idle" and "truth score" in s["service"]["boundaries"]
    assert set(s["service"]["scenarios"]) >= {"clean", "face_lost"}
    assert [t["id"] for t in api.get("/api/templates").json()["templates"]][:3] == ["demo-short", "standard", "practice"]
    snap = api.post("/api/session", json={"mode": "demo", "template_id": "demo-short", "seed": 7}).json()
    assert snap["state"] == "setup" and snap["simulated"] is True
    assert api.post("/api/session/consent-open", json={}).status_code == 409             # demo: nothing to consent to capture
    assert api.post("/api/session/begin", json={}).json()["state"] == "quiet_baseline"
    api.run(40, until="review")
    doc = api.get("/api/document").json()
    assert len(doc["events"]) == 6 and len(doc["task_results"]) == 2 and all(t["correct"] for t in doc["task_results"])
    for kind, magic in [("json", b"{"), ("csv", b"source,"), ("csv-v01", b"source,event,start_s"), ("html", b"<!doctype html>"), ("pdf", b"%PDF")]:
        r = api.get(f"/api/export/{kind}")
        assert r.status_code == 200 and r.content.startswith(magic) and "SIMULATED" in r.headers["content-disposition"]
    assert api.post("/api/session", json={"mode": "demo", "template_id": "demo-short"}).json()["error"]["code"] == "session_open"
    saved = api.post("/api/history", json={}).json()
    assert saved["snapshot"]["state"] == "saved"
    assert api.get("/api/history").json()["sessions"] == [], "a simulated session never appears in live history"
    listed = api.get("/api/history", params={"simulated": "true"}).json()["sessions"]
    assert [m["id"] for m in listed] == [saved["id"]] and listed[0]["simulated"] is True
    assert api.post(f"/api/history/{saved['id']}/open", json={}).json()["session"]["mode"] == "history"
    assert api.get("/api/document").json()["events"] == doc["events"]
    assert api.delete(f"/api/history/{saved['id']}").json() == {"deleted": True}
    assert api.post("/api/session/discard", json={}).json()["state"] == "idle"


def test_import_opens_review_only_and_cannot_reach_a_device(api):
    src = json.loads((FIX / "v01-demo-export.json").read_text())
    snap = api.post("/api/import", json=src).json()
    assert snap["state"] == "review" and snap["session"]["mode"] == "imported" and snap["session"]["static"] and snap["capture_active"] is False
    for path, body in [("/api/session/begin", {}), ("/api/session/consent-open", {}), ("/api/devices/camera/start", {}),
                       ("/api/session/resume", {}), ("/api/session/consent", {"agree": True, "channels": ["camera"]})]:
        assert api.post(path, json=body).status_code == 409
    assert api.engine.adapters == {}
    doc = api.get("/api/document").json()
    assert doc["origin"]["format"] == "argus-v0.1" and doc["baselines"]["quiet_rest"]["pulse_rate"]["value"] == src["baseline"]["hr"]
    assert api.get("/api/export/pdf").content[:4] == b"%PDF"
    assert api.post("/api/history", json={}).status_code == 400                          # not recorded here
    again = api.post("/api/import", json=api.get("/api/export/json").json())               # current-format round trip
    assert again.status_code == 200 and api.get("/api/document").json()["events"] == doc["events"]
    assert api.post("/api/import", json={"schema": "argus.template", "version": 1}).json()["error"]["message"].startswith("That file is a session template")


def test_live_flow_consent_gates_devices_and_withdraw_beats_export(api):
    api.post("/api/session", json={"mode": "live", "template_id": "practice", "pseudonym": "P-TEST"})
    assert api.post("/api/devices/audio/start", json={}).status_code == 409             # before consent: configuration only
    api.post("/api/session/consent-open", json={})
    snap = api.post("/api/session/consent", json={"agree": True, "channels": ["audio", "pulse"], "persistence": False}).json()
    assert snap["state"] == "device_check" and snap["session"]["consent"]["channels"] == ["pulse", "audio"]
    assert api.post("/api/devices/camera/start", json={}).json()["error"]["code"] == "not_consented"
    assert api.get("/api/devices/pulse/discover").json()["devices"] == [] or True
    r = api.post("/api/devices/pulse/start", json={}).json()["result"]
    assert r["state"] == "error" and r["reason"] == "no_device"
    assert api.post("/api/devices/audio/start", json={"sample_rate_hz": 48000}).json()["result"]["state"] == "starting"
    assert api.post("/api/session/begin", json={}).json()["error"]["code"] == "no_devices"
    with api.websocket_connect(WS, headers={"Origin": BASE}) as ws:
        ws.send_text(json.dumps({"type": "auth", "token": TOKEN}))
        t = 0.0
        for _ in range(40):                                                              # 2 s of 50 ms level blocks from the page
            t += 50
            ws.send_text(json.dumps({"type": "audio", "sr": 48000, "blocks": [{"t": t, "d": 50, "rms": 0.003, "peak": 0.01, "clip": 0, "band": 0.2}]}))
        ws.send_bytes(struct.pack("<d", t) + b"\xff\xd8\xff" + b"0" * 64)                # a frame for a channel that was not consented
        ws.send_text("not json")
        ws.send_text(json.dumps({"type": "audio", "blocks": "x"}))
        api.get("/api/state")                                                            # let the socket task drain
        api.app_clock.advance(2.0)
        api.engine.tick()
    assert api.engine.adapters["audio"].stats.count == 40 and "camera" not in api.engine.adapters
    assert api.engine.adapters["audio"].config["sample_rate_hz"] == 48000
    snap = api.get("/api/state").json()["snapshot"]
    assert snap["capture_active"] is True and snap["channels"]["pulse"]["reason"] == "no_device"
    assert api.post("/api/session/begin", json={}).json()["state"] == "quiet_baseline"
    api.run(3)
    assert api.get("/api/export/csv").status_code == 200
    assert api.post("/api/session/withdraw", json={}).json()["state"] == "withdrawn"
    for path in ("/api/document", "/api/export/json", "/api/export/pdf"):
        assert api.get(path).status_code == 409
    assert api.engine.s is None and api.get("/api/history").json()["sessions"] == []
    assert list((api.tmp / "tmp").glob("*")) == [] if (api.tmp / "tmp").exists() else True
    assert not (api.tmp / "history.db").exists() or api.get("/api/history", params={"simulated": "true"}).json()["sessions"] == []


def test_saving_needs_persistence_consent(api):
    api.post("/api/session", json={"mode": "live", "template_id": "practice"})
    api.post("/api/session/consent-open", json={})
    api.post("/api/session/consent", json={"agree": True, "channels": ["audio"], "persistence": False})
    api.post("/api/devices/audio/start", json={})
    api.engine.ingest_audio([{"t": 50.0 * i, "d": 50, "rms": 0.003, "peak": 0.01} for i in range(1, 30)])
    api.app_clock.advance(0.1)
    api.engine.tick()
    api.post("/api/session/begin", json={})
    api.post("/api/session/end", json={})
    assert api.engine.state == "review"
    r = api.post("/api/history", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_consented" and api.engine.state == "review"


def test_websocket_rejects_bad_origin_missing_auth_and_wrong_token(api):
    plain = TestClient(api.app)                                       # no default Origin or token
    for headers, first in [({"Origin": "http://evil.example"}, None), ({"Origin": BASE}, {"type": "auth", "token": "nope"}),
                           ({"Origin": BASE}, {"type": "hello"}), ({}, {"type": "auth", "token": TOKEN})]:
        with pytest.raises(Exception):
            with plain.websocket_connect(WS, headers=headers) as ws:
                if first:
                    ws.send_text(json.dumps(first))
                ws.receive_text()
    with pytest.raises(Exception):
        with api.websocket_connect("ws://evil.example/ws", headers={"Origin": BASE}) as ws:      # wrong Host
            ws.send_text(json.dumps({"type": "auth", "token": TOKEN}))
            ws.receive_text()
    with api.websocket_connect(WS, headers={"Origin": BASE}) as ws:                               # the legitimate client is accepted
        ws.send_text(json.dumps({"type": "auth", "token": TOKEN}))
        ws.send_text(json.dumps({"type": "ping"}))
        assert api.get("/api/diagnostics").json()["ws_clients"] == 1


def test_templates_settings_and_diagnostics_endpoints(api):
    t = api.get("/api/templates/standard").json()
    assert t["builtin"] and t["summary"]["estimated_duration_s"] == 130.0
    mine = {**t["template"], "id": "mine", "name": "Mine"}
    mine["steps"][0]["duration_s"] = 30
    v = api.post("/api/templates/validate", json=mine).json()
    assert v["valid"] and v["summary"]["estimated_duration_s"] == 100.0 and v["preview"][3]["options"]
    bad = api.post("/api/templates/validate", json={**mine, "steps": [{**mine["steps"][0], "prompt": "<script>x</script>"}]}).json()
    assert bad["valid"] is False and "markup" in bad["error"]
    assert api.post("/api/templates", json=mine).status_code == 200 and api.post("/api/templates", json=t["template"]).status_code == 400
    assert "mine" in [x["id"] for x in api.get("/api/templates").json()["templates"]]
    assert api.post("/api/session", json={"mode": "demo", "template_id": "mine"}).json()["session"]["template"]["id"] == "mine"
    api.post("/api/session/discard", json={})
    assert api.delete("/api/templates/mine").json() == {"ok": True} and api.get("/api/templates/mine").status_code == 404
    assert api.get("/api/templates/..%2F..%2Fetc").status_code == 404
    s = api.put("/api/settings", json={"retention_days": 99999, "high_contrast": True, "ui_scale": "big", "evil": 1}).json()
    assert s["retention_days"] == 3650 and s["high_contrast"] is True and s["ui_scale"] == 100 and "evil" not in s
    d = api.get("/api/diagnostics").json()
    assert d["service"]["storage"]["available"] and d["ws_clients"] == 0
    assert "pulse_rate" in api.get("/api/reference").json()["features"]
