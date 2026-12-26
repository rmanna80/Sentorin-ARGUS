"""The link to NEXUS carries an interview record and nothing that was measured."""
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from argus import nexus_link, protocol
from argus.session import EngineError
from tests.support import Rig
from tests.test_api import api  # noqa: F401  (fixture)

REF = {"schema": "nexus.case-reference", "case_id": "0b6c1d6e-1111-4222-8333-444455556666", "case_number": "2026-0042",
       "instance": "Test department", "issued_utc": "2026-12-25T10:00:00+00:00", "title": "must not be kept"}


def finished_demo(case_reference=None):
    rig = Rig()
    e = rig.engine
    e.create_session("demo", protocol.validate_template(protocol.BUILTINS["demo-short"]), seed=11, case_reference=case_reference)
    e.begin()
    rig.run(8.0)
    e.annotate("door opened in the corridor")
    rig.run_until_state("review")
    return e.document()


def test_the_record_holds_what_was_asked_and_noted_and_nothing_measured():
    doc = finished_demo(REF)
    assert any(ev["measurements"] for ev in doc["events"]) and doc["samples"], "the session itself did measure things"
    rec = nexus_link.interview_record(doc)
    assert rec["schema"] == "argus.interview-record" and nexus_link.measurement_keys_in(rec) == []
    text = json.dumps({k: v for k, v in rec.items() if k != "statement"})          # the statement names what is absent
    for word in ("pulse_rate", "eye_opening", "measurements", "latency", "bpm", "coverage", "narrative", "blink_rate", "signal_summary"):
        assert word not in text, word
    assert [p["name"] for p in rec["prompts"]] == [ev["name"] for ev in doc["events"]]
    assert all(p["prompt"] for p in rec["prompts"]) and any("answer" in p for p in rec["prompts"])
    assert rec["notes"][0]["text"] == "door opened in the corridor" and rec["notes"][0]["prompt_name"]
    assert rec["consent"]["agreed"] is False and rec["session"]["source"] == "simulated", "a demo captures nothing, so there is no consent to report"
    assert rec["session"]["began_utc"] and rec["session"]["ended_utc"] and rec["session"]["length_s"] > 5
    assert rec["case_reference"] == {k: REF[k] for k in ("schema", "case_id", "case_number", "instance", "issued_utc")}
    assert "truthful" in rec["statement"]


def test_the_record_is_sealed_and_a_changed_record_is_noticed():
    rec = nexus_link.interview_record(finished_demo())
    assert nexus_link.sealed_ok(rec) and rec["case_reference"] is None
    tampered = copy.deepcopy(rec)
    tampered["notes"][0]["text"] = "something else"
    assert not nexus_link.sealed_ok(tampered)
    assert nexus_link.sealed_ok(json.loads(nexus_link.to_json(rec))), "survives being written to a file and read back"


def test_a_leak_into_the_record_is_an_error_not_a_quiet_extra_field(monkeypatch):
    doc = finished_demo()
    monkeypatch.setattr(nexus_link, "_text", lambda v, n: {"pulse_rate": 80} if v == doc["session"]["pseudonym"] else str(v or "")[:n])
    with pytest.raises(RuntimeError, match="measurement"):
        nexus_link.interview_record(doc)


def test_a_case_reference_is_checked_and_reduced():
    assert "title" not in nexus_link.clean_case_reference(REF)
    for bad in ({}, {"schema": "nexus.case-reference"}, {**REF, "case_id": "../../etc"}, {**REF, "case_number": " "}, {**REF, "schema": "other"}, "x"):
        with pytest.raises(ValueError):
            nexus_link.clean_case_reference(bad)
    with pytest.raises(ValueError):
        Rig().engine.create_session("demo", protocol.validate_template(protocol.BUILTINS["demo-short"]), case_reference={"schema": "nope"})


@pytest.mark.parametrize("address,ok", [("http://127.0.0.1:8000", True), ("http://localhost:8000/", True), ("https://nexus.dept.example", True),
                                        ("http://192.168.1.20:8000", False), ("http://nexus.dept.example", False), ("ftp://127.0.0.1", False),
                                        ("https://user:pw@nexus.example", False), ("", False), ("https://nexus.example/?x=1", False)])
def test_only_this_computer_or_https_is_accepted_as_a_nexus_address(address, ok):
    if ok:
        assert nexus_link.check_address(address).startswith("http")
    else:
        with pytest.raises(nexus_link.SendError):
            nexus_link.check_address(address)


class FakeNexus(BaseHTTPRequestHandler):
    """Answers like NEXUS's /api/v1 for sign-in, the second step and evidence upload. Records what it was sent."""
    seen: list = []
    mfa = False
    accept = True

    def log_message(self, *a):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        FakeNexus.seen.append((self.path, dict(self.headers), raw))
        if self.path == "/api/v1/auth/login":
            d = json.loads(raw)
            if d != {"email": "det@example.org", "password": "correct horse"}:
                return self._send(401, {"detail": "invalid credentials or account locked"})
            return self._send(200, {"mfa_required": True, "mfa_token": "m1"} if FakeNexus.mfa else {"access_token": "tok-1", "token_type": "bearer"})
        if self.path == "/api/v1/auth/mfa":
            return self._send(200, {"access_token": "tok-1"}) if json.loads(raw) == {"mfa_token": "m1", "code": "123456"} else self._send(401, {"detail": "invalid code"})
        if self.path == "/api/v1/evidence/upload":
            if self.headers.get("Authorization") != "Bearer tok-1":
                return self._send(401, {"detail": "not authenticated"})
            item = ({"id": "ev-1", "evidence_number": "E-0007", "status": "uploaded", "sha256": "ab" * 32, "accepted": True} if FakeNexus.accept
                    else {"original_filename": "x", "accepted": False, "status": "rejected", "status_detail": "this record was made for a different case"})
            return self._send(201, {"items": [item], "accepted": int(FakeNexus.accept), "rejected": int(not FakeNexus.accept)})
        if self.path == "/redirect/api/v1/auth/login":
            self.send_response(307); self.send_header("Location", "http://127.0.0.1:1/steal"); self.end_headers(); return
        self._send(404, {"detail": "not found"})

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)


@pytest.fixture
def nexus():
    FakeNexus.seen, FakeNexus.mfa, FakeNexus.accept = [], False, True
    srv = HTTPServer(("127.0.0.1", 0), FakeNexus)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_send_signs_in_uploads_one_file_and_does_not_sign_the_user_out(nexus):
    rec = nexus_link.interview_record(finished_demo(REF))
    out = nexus_link.send(rec, base_url=nexus, email="det@example.org", password="correct horse", filename="ARGUS-x.interview-record.json", acquired_by="Det. A")
    assert out == {"evidence_number": "E-0007", "evidence_id": "ev-1", "status": "uploaded", "sha256": "ab" * 32, "case_id": REF["case_id"]}
    paths = [p for p, _, _ in FakeNexus.seen]
    assert paths == ["/api/v1/auth/login", "/api/v1/evidence/upload"], "no sign-out: NEXUS's sign-out would end the browser session too"
    upload = FakeNexus.seen[1][2]
    assert f'name="case_id"\r\n\r\n{REF["case_id"]}'.encode() in upload and b"correct horse" not in upload
    sent = json.loads(upload.split(b"Content-Type: application/json\r\n\r\n")[1].split(b"\r\n--argus")[0])
    assert sent == rec and nexus_link.sealed_ok(sent) and nexus_link.measurement_keys_in(sent) == []


def test_send_handles_the_second_sign_in_step_refusals_and_redirects(nexus):
    rec = nexus_link.interview_record(finished_demo(REF))
    args = dict(base_url=nexus, email="det@example.org", password="correct horse", filename="r.json")
    FakeNexus.mfa = True
    with pytest.raises(nexus_link.SendError) as e:
        nexus_link.send(rec, **args)
    assert e.value.code == "nexus_mfa"
    assert nexus_link.send(rec, **args, mfa_code="123456")["evidence_number"] == "E-0007"
    FakeNexus.mfa, FakeNexus.accept = False, False
    with pytest.raises(nexus_link.SendError, match="different case"):
        nexus_link.send(rec, **args)
    with pytest.raises(nexus_link.SendError) as e:
        nexus_link.send(rec, **{**args, "password": "wrong"})
    assert e.value.code == "nexus_sign_in" and "wrong" not in str(e.value)
    with pytest.raises(nexus_link.SendError):
        nexus_link.send(rec, **{**args, "base_url": nexus + "/redirect"})          # a redirect is refused, not followed
    with pytest.raises(nexus_link.SendError) as e:
        nexus_link.send(nexus_link.interview_record(finished_demo()), **args)       # no case reference and no case ID
    assert e.value.code == "no_case"
    with pytest.raises(nexus_link.SendError) as e:
        nexus_link.send({**rec, "notes": []}, **args)                               # altered after sealing
    assert e.value.code == "bad_record"


def test_the_api_exports_previews_and_sends_only_on_confirmation(api, nexus):  # noqa: F811
    assert api.post("/api/session", json={"mode": "demo", "template_id": "demo-short", "case_reference": {"schema": "x"}}).status_code == 400
    assert api.post("/api/session", json={"mode": "demo", "template_id": "demo-short", "seed": 5, "case_reference": REF}).status_code == 200
    assert api.get("/api/export/interview-record").status_code in (400, 409), "nothing to export before the session has been reviewed"
    assert api.post("/api/session/begin", json={}).status_code == 200
    api.run(40, until="review")
    r = api.get("/api/export/interview-record")
    assert r.status_code == 200 and r.headers["content-disposition"].endswith('.interview-record.json"')
    rec = r.json()
    assert rec["case_reference"]["case_number"] == "2026-0042" and nexus_link.sealed_ok(rec) and nexus_link.measurement_keys_in(rec) == []
    assert api.get("/api/nexus/preview").json()["prompts"] == rec["prompts"]
    body = {"address": nexus, "email": "det@example.org", "password": "correct horse"}
    assert api.post("/api/nexus/send", json=body).json()["error"]["code"] == "not_confirmed" and FakeNexus.seen == []
    out = api.post("/api/nexus/send", json={**body, "confirm": True})
    assert out.status_code == 200 and out.json()["evidence_number"] == "E-0007"
    bad = api.post("/api/nexus/send", json={**body, "password": "nope", "confirm": True})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "nexus_sign_in" and "nope" not in bad.text
    assert api.post("/api/nexus/send", json={**body, "address": "http://10.0.0.5:8000", "confirm": True}).json()["error"]["code"] == "bad_address"


def live_doc(case_record: bool):
    from tests.support import ScriptedMic
    rig = Rig(mic=ScriptedMic(voice=lambda T: False))
    e = rig.engine
    e.create_session("live", protocol.validate_template(protocol.BUILTINS["demo-short"]), seed=3, case_reference=REF)
    e.open_consent(); e.set_consent(True, ["audio"], case_record=case_record); e.start_channel("audio")
    rig.run(2.0); e.begin()
    for _ in range(900):
        rig.clock.advance(0.1); e.tick()
        if e.state == "baseline_review":
            e.baseline_decision("continue")
        if e.state == "review":
            break
    assert e.state == "review"
    return e.document()


def test_a_record_of_a_real_session_needs_the_participants_yes():
    with pytest.raises(nexus_link.NotConsented):
        nexus_link.interview_record(live_doc(case_record=False))
    rec = nexus_link.interview_record(live_doc(case_record=True))
    assert rec["session"]["source"] == "live" and rec["consent"]["agreed"] is True and rec["consent"]["record_for_case_agreed"] is True
    assert rec["consent"]["inputs_agreed"] == ["audio"] and rec["case_reference"]["case_number"] == "2026-0042"


def test_the_api_refuses_a_record_the_participant_did_not_agree_to(api, nexus):  # noqa: F811
    api.post("/api/session", json={"mode": "live", "template_id": "demo-short", "case_reference": REF})
    api.post("/api/session/consent-open", json={})
    api.post("/api/session/consent", json={"agree": True, "channels": ["audio"]})
    assert api.engine.s.consent["case_record"] is False and api.engine.s.consent["version"] == 3, "the yes is never assumed"
    api.post("/api/session/withdraw", json={})
    api.post("/api/session", json={"mode": "live", "template_id": "demo-short"})
    api.post("/api/session/consent-open", json={})
    api.post("/api/session/consent", json={"agree": True, "channels": ["audio"], "case_record": True})
    assert api.engine.s.consent["case_record"] is True
    api.post("/api/session/withdraw", json={})

    assert api.post("/api/import", json=live_doc(case_record=False)).status_code == 200        # a finished session without the yes
    assert api.engine.state == "review"
    for call in (lambda: api.get("/api/export/interview-record"), lambda: api.get("/api/nexus/preview"),
                 lambda: api.post("/api/nexus/send", json={"address": nexus, "email": "det@example.org", "password": "correct horse", "confirm": True})):
        r = call()
        assert r.status_code == 409 and r.json()["error"]["code"] == "no_consent", r.text
    assert FakeNexus.seen == [], "nothing was sent"
    assert api.get("/api/export/pdf").status_code == 200, "the ordinary report is unaffected"
