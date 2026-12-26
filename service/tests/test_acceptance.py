"""The two acceptance tests from the master brief, section 8.

1. Stable microphone, temporarily lost face, no USB sensor: the app keeps the good audio
   baseline, explains the face failure, allows a camera-only retry, leaves pulse
   unavailable, finishes, and every export reproduces those facts.
2. Withdrawing mid-retry leaves no capture and no unsaved data.
"""
import csv
import io
import json
import pytest
from pypdf import PdfReader
from argus import reports
from argus.session import EngineError
from support import Rig, ScriptedCamera, ev

T0 = 1000.0


def lost_face_rig():
    # face is out of frame from 8 s to 50 s after the clock starts (~6-48 s into the 60 s quiet baseline)
    return Rig(camera=ScriptedCamera(face=lambda T: 0 if T0 + 8 <= T < T0 + 50 else 1), start=T0)


def to_first_review(rig):
    e = rig.live()
    assert rig.made["pulse"].state == "error" and rig.made["pulse"].reason == "no_device"     # no USB sensor
    e.begin()
    rig.run_until_state("baseline_review")
    return e


def test_lost_face_no_usb_session_end_to_end():
    rig = lost_face_rig()
    e = to_first_review(rig)

    # --- the audio baseline succeeded and is kept; camera and pulse are explained --------------------
    pr = e.pending_review
    assert pr["reference"] == "quiet_rest" and pr["ok"] == ["audio"]
    weak = {w["channel"]: w for w in pr["weak"]}
    assert set(weak) == {"camera", "pulse"}
    eye = weak["camera"]["features"][0]
    assert eye["status"] == "insufficient" and "baseline_low_coverage" in eye["reasons"]
    assert next(iter(eye["rejections"])) == "no_face" and eye["rejections"]["no_face"] > 0.6
    assert next(iter(weak["pulse"]["features"][0]["rejections"])) == "no_device"
    audio_before = dict(e.s.baselines.entries["quiet_rest"]["audio_level"])
    assert audio_before["status"] == "ok" and audio_before["intervals"] == [[0.0, 60.0]] and audio_before["coverage"] == 1.0
    notice = e.s.notices[-1]["message"]
    assert "Camera: No face was tracked" in notice and "Pulse + motion: No device is connected" in notice

    # --- camera-only retry ---------------------------------------------------------------------------
    e.baseline_decision("retry", ["camera"])
    assert e.state == "quiet_baseline" and e.event.kind == "baseline_retry" and e.event.channels == ["camera"]
    assert e.snapshot()["step"]["channels"] == ["camera"]
    rig.run_until_state("speaking_baseline")          # retry passes; pulse was not retried and does not re-prompt
    q = e.s.baselines.entries["quiet_rest"]
    assert q["audio_level"] == audio_before, "a successful channel must be untouched by another channel's retry"
    assert q["eye_opening"]["status"] == "ok" and q["eye_opening"]["events"] == [1]
    assert q["eye_opening"]["intervals"] == [[60.0, 120.0]] and q["eye_opening"]["attempts"] == 2
    assert q["pulse_rate"]["status"] == "insufficient" and q["pulse_rate"]["value"] is None

    # --- finish the session --------------------------------------------------------------------------
    rig.run_until_state("review")
    assert not e.adapters and all(a.closed for a in rig.made.values()), "devices are released at review"
    doc = e.document()
    names = [x["name"] for x in doc["events"]]
    assert names == ["Quiet baseline", "Quiet baseline (retry 1: camera)", "Neutral speech", "Memory cue",
                     "Timed arithmetic", "Recognition", "Recovery"]
    assert all(x["status"] == "finished" for x in doc["events"])
    for x in doc["events"]:                                             # pulse stays unavailable, with the reason
        m = x["measurements"]["pulse_rate"]
        assert m["value"] is None and m["change"] is None and m["state"] == "Unavailable"
        assert m["reason"] == "no_device" or m["underlying"] == "no_device"
    first = ev(doc, "Quiet baseline")["measurements"]["eye_opening"]
    assert first["value"] is None and first["underlying"] == "no_face"
    arith = ev(doc, "Timed arithmetic")["measurements"]
    assert arith["eye_opening"]["change"] is not None and arith["audio_level"]["change"] is not None
    assert arith["audio_level"]["baseline"] == audio_before["value"]
    assert [t["correct"] for t in doc["task_results"]] == [True, True]

    # --- every export reproduces the same facts ------------------------------------------------------
    j = json.loads(reports.to_json(doc))
    assert j["baselines"]["quiet_rest"]["audio_level"]["intervals"] == [[0.0, 60.0]]
    assert j["baselines"]["quiet_rest"]["eye_opening"]["events"] == [1]
    assert j["channels"]["pulse"]["selected"] is True and j["devices"]["pulse"]["state"] == "error"
    assert any("No face was tracked" in n["message"] for n in j["notices"])

    rows = list(csv.DictReader(io.StringIO(reports.to_event_csv(doc))))
    pulse = [r for r in rows if r["feature"] == "pulse_rate"]
    assert len(pulse) == 7 and all(r["value"] == "" and r["change"] == "" for r in pulse)
    assert all(r["reason"] in ("no_device", "insufficient_coverage", "event_shorter_than_window") for r in pulse)
    a_csv = next(r for r in rows if r["event"] == "Timed arithmetic" and r["feature"] == "audio_level")
    assert float(a_csv["change"]) == arith["audio_level"]["change"] and float(a_csv["baseline"]) == audio_before["value"]
    assert next(r for r in rows if r["event"] == "Quiet baseline" and r["feature"] == "eye_opening")["value"] == ""

    legacy = list(csv.reader(io.StringIO(reports.to_v01_csv(doc))))
    assert ",".join(legacy[0]) == reports.V01_HEADER and len(legacy) == 8
    arith_row = next(r for r in legacy if r[1] == "Timed arithmetic")
    assert arith_row[0] == "live" and arith_row[4] == "" and float(arith_row[7]) == arith["audio_level"]["changes"]["quiet_rest"]["change"]

    html = reports.to_html(doc)
    assert "No face was tracked" in html and "No device is connected" in html and "SIMULATED" not in html
    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(io.BytesIO(reports.to_pdf(doc))).pages)
    assert "Quiet baseline (retry 1: camera)" in text and "No face was tracked" in text
    assert "No device is connected" in text and "SIMULATED" not in text
    shown = reports._fmt(arith["audio_level"]["change"], "audio_level", True)
    assert shown in text and shown in html, "the PDF and HTML show the same signed change as JSON and CSV"


def test_withdraw_mid_retry_leaves_nothing():
    rig = lost_face_rig()
    e = to_first_review(rig)
    e.baseline_decision("retry", ["camera"])
    rig.run(10.0)
    assert e.state == "quiet_baseline" and len(e.s.samples) > 500 and e.s.events
    old = dict(rig.made)
    gen = e.generation

    info = e.withdraw()

    assert e.state == "withdrawn" and e.s is None and e.generation == gen + 1 and info["had_session"]
    assert e.adapters == {} and e.event is None and e.pending_review is None and e.latest == {}
    for a in old.values():                                 # every device released, nothing buffered
        assert a.closed and a.state == "off" and len(a._buf) == 0
    assert old["camera"].cleaned and old["audio"].cleaned
    for p in e.proc.values():
        assert not getattr(p, "obs", None) and not getattr(p, "blocks", None) and not getattr(p, "_rows", None)
    with pytest.raises(EngineError):
        e.document()
    snap = e.snapshot()
    assert snap["session"] is None and snap["capture_active"] is False
    assert "cannot be recalled" in snap["last_withdrawal"]["note"]

    # late callbacks and queued data cannot repopulate the cleared session
    assert old["camera"]._put("late frame") is False
    assert e.ingest_audio([{"t": 1.0, "d": 50, "rms": 0.1, "peak": 0.2}]) is False
    assert e.ingest_frame(b"\xff\xd8late", 1.0) is False
    with pytest.raises(EngineError):
        e.start_channel("camera")                          # a pending device request loses to withdrawal
    rig.run(5.0)
    assert e.s is None and e.state == "withdrawn" and e.samples_since(0) == (0, [])
    for a in old.values():
        assert a.poll(rig.clock.now()) == []
