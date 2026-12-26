"""State machine, consent, isolation, failure cases, baselines and comparisons."""
import copy
import json
import socket
import pytest
from argus import protocol, reports
from argus.adapters import simulator
from argus.features import FEATURES, HOP_S
from argus.review import compare, expected_count
from argus.session import CAPTURE_STATES, Engine, EngineError, TRANSITIONS
from argus.timebase import ManualClock
from support import Rig, ScriptedCamera, ScriptedMic, ScriptedPulse, ev

T0 = 1000.0


# ---- state machine ---------------------------------------------------------------------------------------
def test_demo_walks_the_documented_states_in_order():
    rig = Rig()
    e = rig.engine
    seen = [e.state]
    e.create_session("demo", protocol.validate_template(protocol.BUILTINS["demo-short"]), seed=3)
    seen.append(e.state)
    e.begin()
    rig.run(60, until=lambda en: seen.append(en.state) if en.state != seen[-1] else None or en.state == "review")
    assert seen == ["idle", "setup", "quiet_baseline", "speaking_baseline", "tasks", "recovery", "review"]
    assert e.t() == pytest.approx(35.0, abs=0.11), "the hardware-free demo is about 35 seconds"
    e.discard()
    assert e.state == "idle" and e.s is None


def test_every_transition_target_is_a_known_state_and_illegal_moves_raise():
    assert all(t in TRANSITIONS for targets in TRANSITIONS.values() for t in targets)
    e = Engine(ManualClock())
    for call in (e.begin, e.skip, e.end, e.resume, lambda: e.respond("x"), lambda: e.pause(), e.open_consent,
                 lambda: e.set_consent(True, ["audio"]), lambda: e.baseline_decision("retry"), lambda: e.start_channel("audio")):
        with pytest.raises((EngineError, AttributeError)) as err:
            call()
        assert err.type is EngineError, "illegal actions are refused cleanly, never crash"
    with pytest.raises(EngineError):
        e._go("review") or e._go("tasks")


def test_live_requires_consent_before_any_device_exists():
    rig = Rig()
    e = rig.engine
    e.create_session("live", protocol.validate_template(protocol.BUILTINS["standard"]))
    assert e.adapters == {} and rig.made == {}
    with pytest.raises(EngineError):
        e.start_channel("camera")                        # setup: configuration only
    with pytest.raises(EngineError):
        e.begin()
    e.open_consent()
    assert e.state == "consent" and rig.made == {}
    with pytest.raises(EngineError):
        e.start_channel("camera")
    e.set_consent(False, ["camera", "audio"])            # declined
    assert e.state == "idle" and e.s is None and rig.made == {}


def test_consent_scopes_devices_and_unconsented_input_is_refused():
    rig = Rig()
    e = rig.live(channels=("audio",))
    assert set(e.adapters) == {"audio"} and e.s.consent["channels"] == ["audio"] and e.s.consent["raw_recording"] is False
    with pytest.raises(EngineError) as err:
        e.start_channel("camera")
    assert err.value.code == "not_consented"
    assert e.ingest_frame(b"\xff\xd8", 1.0) is False
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    assert doc["channels"]["camera"] == {"label": "Camera", "selected": False, "reason": "not_selected"}
    assert all(x["measurements"]["eye_opening"]["reason"] == "not_selected" for x in doc["events"])
    assert "eye_opening" not in doc["samples"] and "audio_level" in doc["samples"]


@pytest.mark.parametrize("stage", ["setup", "consent", "device_check", "baseline_review", "paused"])
def test_withdraw_during_initialization_and_everywhere_else(stage):
    rig = Rig(camera=ScriptedCamera(face=lambda T: 0))
    e = rig.engine
    e.create_session("live", protocol.validate_template(protocol.BUILTINS["practice"]))
    if stage != "setup":
        e.open_consent()
    if stage not in ("setup", "consent"):
        e.set_consent(True, ["camera", "audio"])
        e.start_channel("audio")                         # camera request still pending
    if stage in ("baseline_review", "paused"):
        e.start_channel("camera")
        rig.run(1.0)
        e.begin()
        if stage == "paused":
            e.pause("hidden")
        else:
            rig.run_until_state("baseline_review")
    assert e.state == stage
    e.withdraw()
    assert e.state == "withdrawn" and e.s is None and e.adapters == {}
    assert all(a.closed for a in rig.made.values())
    with pytest.raises(EngineError):
        e.start_channel("camera")
    rig.run(2.0)
    assert e.snapshot()["session"] is None
    e.create_session("demo", protocol.validate_template(protocol.BUILTINS["demo-short"]))    # usable again afterwards
    assert e.state == "setup"


# ---- isolation between demo, live and imported -------------------------------------------------------------
def test_simulated_and_live_inputs_cannot_mix():
    rig = Rig(mic=simulator.SimAudio(simulator.SimWorld()))
    e = rig.engine
    e.create_session("live", protocol.validate_template(protocol.BUILTINS["standard"]))
    e.open_consent()
    with pytest.raises(EngineError) as err:
        e.set_consent(True, ["audio"])
    assert err.value.code == "isolation"
    e.withdraw()
    with pytest.raises(EngineError):
        e.create_session("live", protocol.validate_template(protocol.BUILTINS["standard"]), scenario="face_lost")
    d = Rig().demo()
    assert all(a.kind == "simulated" for a in d.adapters.values())
    assert d.ingest_audio([{"t": 1, "d": 50, "rms": 0.5, "peak": 0.6}]) is False
    assert d.ingest_frame(b"\xff\xd8", 1.0) is False
    with pytest.raises(EngineError):
        d.start_channel("audio")


def test_a_missing_live_channel_stays_empty_and_demo_is_labelled_everywhere():
    rig = Rig()
    e = rig.live(channels=("camera", "audio", "pulse"), template="practice")
    e.begin()
    rig.run(4.0)
    pulse = [s for s in e.s.samples if s.feature == "pulse_rate"]
    assert pulse and all(s.value is None and s.reasons == ("no_device",) for s in pulse)
    demo = Rig().demo()
    Rig.run_until_state
    r2 = Rig()
    d = r2.demo()
    r2.run_until_state("review")
    doc = d.document()
    assert doc["session"]["simulated"] and doc["session"]["source_mode"] == "demo" and "SIMULATED" in doc["session"]["label"]
    assert all(dev["simulated"] and dev["kind"] == "simulated" for dev in doc["devices"].values())
    assert reports.to_event_csv(doc).splitlines()[1].startswith("simulated,")
    assert reports.to_v01_csv(doc).splitlines()[1].startswith("simulated,")
    assert "SIMULATED" in reports.filename(doc, "pdf") and "SIMULATED SESSION" in reports.to_html(doc)


def test_an_imported_or_saved_document_can_never_start_capture():
    rig = Rig()
    d = rig.demo()
    rig.run_until_state("review")
    doc = copy.deepcopy(d.document())
    d.discard()
    e = rig.engine
    e.open_document(doc, "imported")
    assert e.state == "review" and e.adapters == {} and e.snapshot()["session"]["static"] is True
    for call in (e.begin, e.open_consent, lambda: e.start_channel("camera"), e.resume, lambda: e.set_consent(True, ["camera"])):
        with pytest.raises(EngineError):
            call()
    assert e.ingest_audio([{"t": 1, "d": 50, "rms": 0.5, "peak": 0.6}]) is False
    before = json.dumps(doc, sort_keys=True)
    rig.run(3.0)
    assert e.adapters == {} and rig.made == {} and json.dumps(e.document(), sort_keys=True) == before, "replay never changes the original"


# ---- failure cases ---------------------------------------------------------------------------------------
def test_permission_loss_stops_the_channel_until_an_explicit_retry():
    rig = Rig()
    e = rig.live(channels=("camera", "audio"), template="practice")
    e.begin()
    rig.run(5.0)
    e.channel_lost("camera", "permission_denied", "Camera permission was revoked")
    rig.run(5.0)
    snap = e.snapshot()
    assert snap["condition"] == "degraded" and snap["channels"]["camera"]["status"] == "unavailable"
    assert snap["channels"]["camera"]["reason"] == "permission_denied" and snap["channels"]["audio"]["status"] == "ok"
    assert any(n["code"] == "channel_lost" and "stays off until you retry" in n["message"] for n in e.s.notices)
    assert e.latest["eye_opening"].reasons == ("permission_denied",)
    assert rig.made["camera"]._put("frame") is False, "nothing resumes by itself"
    n_before = len([s for s in e.s.samples if s.feature == "eye_opening" and s.value is not None])
    rig.run(3.0)
    assert len([s for s in e.s.samples if s.feature == "eye_opening" and s.value is not None]) == n_before
    e.start_channel("camera")                                         # explicit, visible restart
    rig.run(3.0)
    assert e.snapshot()["channels"]["camera"]["status"] == "ok" and rig.made["camera"].stats.reconnects == 1
    assert e.latest["eye_opening"].value is not None


def test_multiple_faces_silence_and_clipping_surface_as_reasons():
    rig = Rig(camera=ScriptedCamera(face=lambda T: 2), mic=ScriptedMic(rms=lambda T: 0.0))
    e = rig.live(channels=("camera", "audio"), template="practice")
    rig.run(2.0)
    snap = e.snapshot()
    assert (snap["channels"]["camera"]["status"], snap["channels"]["camera"]["reason"]) == ("limited", "multiple_faces")
    assert (snap["channels"]["audio"]["status"], snap["channels"]["audio"]["reason"]) == ("limited", "audio_silent")
    assert "More than one face" in snap["channels"]["camera"]["text"]
    rig2 = Rig(mic=ScriptedMic(rms=lambda T: 0.9))                    # peak = min(1, rms*3) = 1.0 -> clipping
    e2 = rig2.live(channels=("audio",), template="practice")
    rig2.run(2.0)
    assert e2.snapshot()["channels"]["audio"]["reason"] == "audio_clipping"


def test_stale_data_is_flagged_and_never_shown_as_current():
    cam = ScriptedCamera()
    rig = Rig(camera=cam)
    e = rig.live(channels=("camera", "audio"), template="practice")
    e.begin()
    rig.run(3.0)
    cam._next = None                                                  # frames stop arriving, the device did not report an error
    rig.run(4.0)
    assert e.latest["eye_opening"].value is None and e.latest["eye_opening"].reasons == ("stale",)
    assert e.snapshot()["channels"]["camera"]["reason"] == "stale"


def test_hidden_window_stops_capture_and_only_an_explicit_resume_restarts_it():
    rig = Rig()
    e = rig.live(channels=("camera", "audio"), template="practice")
    e.begin()
    rig.run(6.0)
    remaining = e.remaining()
    e.pause("hidden")
    assert e.state == "paused" and all(a.state == "off" for a in e.adapters.values()) and not e.snapshot()["capture_active"]
    assert e.ingest_audio([{"t": 1, "d": 50, "rms": 0.5, "peak": 0.6}]) is False
    n = len(e.s.samples)
    rig.run(20.0)
    assert e.state == "paused" and len(e.s.samples) == n and e.remaining() == pytest.approx(remaining)
    with pytest.raises(EngineError):
        e.start_channel("camera")                                     # devices cannot restart behind a hidden pause
    e.resume()
    assert e.state == "quiet_baseline" and all(a.state == "starting" for a in e.adapters.values())
    rig.run_until_state("speaking_baseline", "baseline_review")
    q = e.document()["events"][0]
    assert q["pauses"] == [[6.0, 26.0]] and q["active_s"] == pytest.approx(30.0, abs=0.11) and q["duration_s"] == pytest.approx(50.0, abs=0.11)
    assert any(n["code"] == "hidden" for n in e.s.notices)


def test_user_pause_freezes_the_prompt_and_excludes_the_interval():
    rig = Rig()
    e = rig.demo()
    rig.run(8.0)                                                      # 2 s into neutral speech
    e.pause()
    rig.run(5.0)
    assert e.state == "paused" and e.snapshot()["step"]["remaining_s"] == pytest.approx(4.0, abs=0.11)
    paused = [s for s in e.s.samples if 8.6 < s.t <= 12.9]
    assert paused and all(s.value is None and s.reasons == ("capture_paused",) for s in paused)
    e.resume()
    rig.run_until_state("review", "baseline_review")
    # a 5 s pause inside a 6 s speaking baseline leaves too few clean pulse windows: the app asks, it does not guess
    assert [w["channel"] for w in e.pending_review["weak"]] == ["pulse"]
    assert e.pending_review["weak"][0]["features"][0]["reasons"] == ["baseline_insufficient_samples"]
    e.baseline_decision("continue")
    rig.run_until_state("review")
    sp = ev(e.document(), "Neutral speech")
    assert sp["pauses"] == [[8.0, 13.0]] and sp["active_s"] == pytest.approx(6.0, abs=0.11)
    assert sp["measurements"]["audio_level"]["coverage"] >= 0.8


def test_partial_session_and_skip_no_response_incorrect_are_distinct():
    rig = Rig()
    e = rig.demo()
    rig.run(15.5, answer=False)                                       # into arithmetic
    wrong = next(o for o in e.event.step["options"] if o != e.event.step["correct"])
    e.respond(wrong)
    with pytest.raises(EngineError):
        e.respond(wrong)
    with pytest.raises(EngineError):
        e.respond("not an option")
    rig.run(7.0, answer=False)
    e.skip()                                                          # recognition skipped
    rig.run(2.0, answer=False)
    e.end()                                                           # ended during recovery
    assert e.state == "review"
    doc = e.document()
    assert [x["status"] for x in doc["events"]] == ["finished", "finished", "finished", "finished", "skipped", "ended"]
    a, r = doc["task_results"]
    assert (a["status"], a["correct"], a["answer"]) == ("answered", False, wrong)
    assert (r["status"], r["correct"], r["answer"]) == ("skipped", None, None)
    rig2 = Rig()
    e2 = rig2.demo()
    rig2.run_until_state("review", limit=60) if False else rig2.run(40, answer=False, until=lambda en: en.state == "review")
    assert [t["status"] for t in e2.document()["task_results"]] == ["no_response", "no_response"]
    assert all(t["correct"] is None for t in e2.document()["task_results"])


def test_no_outbound_network_and_missing_speech_model_do_not_block_a_session(monkeypatch):
    def refuse(self, *a, **k):
        raise AssertionError("ARGUS attempted an outbound connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    rig = Rig()
    e = rig.engine
    e.create_session("live", protocol.validate_template(protocol.BUILTINS["practice"]))
    e.open_consent()
    e.set_consent(True, ["audio"], transcription=True)
    assert e.s.consent["transcriber"]["available"] is False and e.s.consent["transcriber"]["reason"] == "model_missing"
    e.start_channel("audio")
    rig.run(1.0)
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    assert doc["features"]["speaking_rate"]["enabled"] is False and "speaking_rate" not in doc["samples"]
    assert ev(doc, "Timed arithmetic")["measurements"]["audio_level"]["value"] is not None, "level features still work"


# ---- baselines and comparisons -----------------------------------------------------------------------------
def test_signed_change_60_against_70_is_minus_10_end_to_end():
    assert compare(FEATURES["pulse_rate"], {"value": 60.0, "median": 60.0, "reason": None}, {"value": 70.0, "median": 70.0, "n": 5, "spread": 1.0})["change"] == -10.0
    rig = Rig(pulse=ScriptedPulse(bpm=lambda T: 70.0 if T < T0 + 2 + 75 + 5 else 60.0))     # drops after the memory cue
    e = rig.live(channels=("pulse",), template="standard")
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    m = ev(doc, "Recognition")["measurements"]["pulse_rate"]
    assert m["baseline"] == pytest.approx(70.0, abs=0.1) and m["value"] == pytest.approx(60.0, abs=0.1)
    assert m["change"] == pytest.approx(-10.0, abs=0.15) and m["change"] < 0
    assert "10.0 bpm below quiet rest" in " ".join(ev(doc, "Recognition")["narrative"])
    row = next(r for r in reports.to_event_csv(doc).splitlines() if r.split(",")[4] == "Recognition" and ",pulse_rate," in r)
    assert float(row.split(",")[14]) == m["change"]
    rec = ev(doc, "Recovery")["measurements"]["pulse_rate"]
    assert rec["drift"] is True and rec["state"] == "Recalibrate", "recovery that does not return is flagged, not hidden"
    assert doc["baselines"]["quiet_rest"]["pulse_rate"]["value"] == pytest.approx(70.0, abs=0.1), "the baseline is never moved"


def test_zero_and_constant_baselines_give_a_change_but_no_standard_score():
    rig = Rig()
    e = rig.live(channels=("camera", "audio"), template="standard")
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    b = doc["baselines"]["quiet_rest"]["speech_fraction"]
    assert b["status"] == "ok" and b["value"] == 0.0 and b["spread"] == 0.0
    m = ev(doc, "Timed arithmetic")["measurements"]["speech_fraction"]
    assert m["change"] == 0.0 and m["z"] is None and m["changes"]["quiet_rest"]["z_reason"] == "scale_unstable"
    assert json.dumps(doc).count("NaN") == 0 and json.dumps(doc).count("Infinity") == 0


def test_speaking_is_compared_with_the_speaking_reference_and_both_are_kept():
    rig = Rig()
    e = rig.engine
    t = copy.deepcopy(protocol.BUILTINS["demo-short"])
    t["id"] = "spoken"
    t["steps"].insert(3, {"id": "talk", "type": "question", "name": "Neutral question", "prompt": "Describe your morning.",
                          "duration_s": 7.0, "spoken": True})
    e.create_session("demo", protocol.validate_template(t), seed=5)
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    talk = ev(doc, "Neutral question")
    a = talk["measurements"]["audio_level"]
    assert talk["comparison_baseline"] == "neutral_speech"
    assert abs(a["change"]) < 4 and a["changes"]["quiet_rest"]["change"] > 15, "speech vs speech is small; speech vs silence is not"
    assert a["baseline"] == doc["baselines"]["neutral_speech"]["audio_level"]["value"]
    assert talk["speech"]["speech_time_s"] > 4 and ev(doc, "Recovery")["speech"]["speech_time_s"] == 0
    assert ev(doc, "Recovery")["comparison_baseline"] == "quiet_rest"


def test_coverage_denominators_and_short_prompts():
    pulse, eye = FEATURES["pulse_rate"], FEATURES["eye_opening"]
    assert expected_count(pulse, 15.0) == 25 and expected_count(eye, 15.0) == 29 and expected_count(pulse, 3.0) == 1
    rig = Rig()
    d = rig.demo(scenario="motion_burst")
    rig.run_until_state("review")
    doc = d.document()
    cue = ev(doc, "Memory cue")["measurements"]["pulse_rate"]
    assert cue["value"] is None and cue["reason"] == "event_shorter_than_window"
    arith = ev(doc, "Timed arithmetic")["measurements"]["pulse_rate"]
    assert arith["value"] is None and (arith["reason"] == "motion" or arith["underlying"] == "motion")
    assert "Movement exceeded the limit" in " ".join(ev(doc, "Timed arithmetic")["narrative"])
    for x in doc["events"]:
        for m in x["measurements"].values():
            assert 0.0 <= m["coverage"] <= 1.0 and m["n"] <= max(m.get("expected", 0), m["n"])
            assert all(0 <= v <= 1 for v in m["rejections"].values())
            if m["value"] is not None:
                assert m["coverage"] >= 0.5 and m["valid_s"] == pytest.approx(min(x["active_s"], m["n"] * HOP_S))


def test_extend_pools_and_continue_marks_unavailable():
    rig = Rig(camera=ScriptedCamera(face=lambda T: 0 if T < T0 + 2 + 22 else 1))
    e = rig.live(channels=("camera", "audio"), template="practice")     # 30 s quiet baseline; face appears at 22 s
    e.begin()
    rig.run_until_state("baseline_review")
    assert [w["channel"] for w in e.pending_review["weak"]] == ["camera"]
    e.baseline_decision("extend", ["camera"], seconds=20)
    rig.run_until_state("speaking_baseline")
    b = e.s.baselines.entries["quiet_rest"]["eye_opening"]
    assert b["status"] == "ok" and b["events"] == [0, 1] and b["intervals"] == [[0.0, 30.0], [30.0, 50.0]]
    assert e.s.baselines.entries["quiet_rest"]["audio_level"]["events"] == [0]

    rig2 = Rig(camera=ScriptedCamera(face=lambda T: 0))
    e2 = rig2.live(channels=("camera", "audio"), template="practice")
    e2.begin()
    rig2.run_until_state("baseline_review")
    e2.baseline_decision("continue")
    assert e2.state == "speaking_baseline" and e2.waived == {"camera"}
    rig2.run_until_state("review")                                       # no further prompts about the waived channel
    doc = e2.document()
    m = ev(doc, "Timed arithmetic")["measurements"]
    assert m["eye_opening"]["value"] is None and m["audio_level"]["change"] is not None
    assert any(n["code"] == "baseline_continue" for n in doc["notices"])


def test_results_are_deterministic_ordered_and_keep_task_identity_out_of_measurements():
    docs = []
    for _ in range(2):
        rig = Rig()
        d = rig.demo(seed=42)
        rig.run_until_state("review")
        doc = d.document()
        for k in ("id", "pseudonym", "created_utc"):
            doc["session"][k] = "x"
        docs.append(json.dumps(doc, sort_keys=True))
    assert docs[0] == docs[1], "same seed and clock -> identical document"
    doc = json.loads(docs[0])
    assert doc["session"]["template"]["seed"] == 42
    rec = next(t for t in doc["task_results"] if t["type"] == "recognition")
    assert rec["options_displayed"][rec["generated"]["target_position"]] == rec["correct_answer"] and len(rec["options_displayed"]) == 5
    starts = [x["start_s"] for x in doc["events"]]
    assert starts == sorted(starts) and all(a["end_s"] <= b["start_s"] + 1e-6 for a, b in zip(doc["events"], doc["events"][1:]))
    for series in doc["samples"].values():
        assert series["t"] == sorted(series["t"]) and len(series["t"]) == len(series["v"]) == len(series["r"])
    blob = json.dumps({"events": [{k: v for k, v in x.items() if k not in ("prompt", "guide")} for x in doc["events"]], "samples": doc["samples"]})
    assert rec["correct_answer"] not in blob and '"correct"' not in blob and "target_position" not in blob
    assert doc["model"]["enabled"] is False


def test_demo_does_not_depend_on_the_face_model_or_any_download():
    """Found by the frozen-build smoke test: a missing face model must not touch the simulated camera."""
    class BrokenFaceWorker:
        error, latency_ms, dropped = "ModuleNotFoundError: mediapipe", [], 0
        def flush(self): pass
        def submit(self, *a): return False
    rig = Rig()
    rig.engine.face_worker = BrokenFaceWorker()
    d = rig.demo()
    rig.run_until_state("review")
    assert ev(d.document(), "Timed arithmetic")["measurements"]["eye_opening"]["value"] is not None
    live = Rig()
    live.engine.face_worker = BrokenFaceWorker()
    e = live.live(channels=("camera", "audio"), template="practice")
    live.run(2.0)
    assert e.snapshot()["channels"]["camera"]["reason"] in ("face_service_unavailable", None)


def test_signal_summary_says_insufficient_and_what_to_do():
    rig = Rig(camera=ScriptedCamera(face=lambda T: 0), mic=ScriptedMic(rms=lambda T: 0.0))
    e = rig.live(channels=("camera", "audio", "pulse"), template="practice")
    e.channel_lost("camera")                                         # nothing can start: force a session on a muted microphone only
    e.start_channel("camera")
    rig.made["audio"].state = "ok"
    e.origin = rig.clock.now()
    e._start_step(0)
    rig.run_until_state("baseline_review")
    e.baseline_decision("continue")
    rig.run_until_state("review")
    doc = e.document()
    s = doc["signal_summary"]
    assert s["status"] == "insufficient" and s["headline"].startswith("Insufficient signal")
    assert s["channels"]["camera"]["reasons"][0] == "no_face" and "Centre one face" in s["channels"]["camera"]["recovery"][0]
    assert s["channels"]["pulse"]["reasons"][0] == "no_device" and "Connect the device" in s["channels"]["pulse"]["recovery"][0]
    assert s["channels"]["audio"]["reasons"][0] == "audio_silent" and "Unmute" in s["channels"]["audio"]["recovery"][0]
    html = reports.to_html(doc)
    assert "Insufficient signal" in html and "Centre one face in the camera view" in html
    assert b"%PDF" == reports.to_pdf(doc)[:4]
    good = Rig()
    d = good.demo()
    good.run_until_state("review")
    gs = d.document()["signal_summary"]
    assert gs["status"] == "partial" and gs["channels"]["camera"]["status"] == "ok", "the 3 s cue cannot hold a pulse window"
    assert gs["channels"]["pulse"]["reasons"] == ["event_shorter_than_window"] and "longer prompts" in gs["channels"]["pulse"]["recovery"][0]


def test_a_processing_fault_ends_capture_and_keeps_what_was_collected():
    rig = Rig()
    e = rig.live(channels=("camera", "audio"), template="practice")
    e.begin()
    rig.run(12.0)
    n = len(e.s.samples)
    e.fail("ValueError")
    assert e.state == "failed" and e.adapters == {} and all(a.closed for a in rig.made.values())
    doc = e.document()
    assert doc["events"][0]["status"] == "ended" and len(doc["events"]) == 1 and n > 100
    assert any(x["code"] == "failed" and "nothing was estimated" in x["message"] for x in doc["notices"])
    for call in (e.begin, e.resume, lambda: e.start_channel("camera")):
        with pytest.raises(EngineError):
            call()
    e.discard()
    assert e.state == "idle" and e.s is None


def test_a_prompt_answered_at_a_different_head_angle_is_marked_not_hidden():
    """Real video showed face ratios moving with head angle alone, so the comparison is kept and flagged."""
    start = 1000.0
    rig = Rig(camera=ScriptedCamera(pose=lambda T: (2.0, -1.0) if T < start + 95 else (15.0, -1.0)), start=start)
    e = rig.live(channels=("camera", "audio"))
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    base = [ev for ev in doc["events"] if ev["type"] in ("quiet_baseline", "speaking_baseline")]
    later = [ev for ev in doc["events"] if ev["type"] not in ("quiet_baseline", "speaking_baseline") and ev["start_s"] > 100]
    assert later and all("caution" not in m for ev in base for m in ev["measurements"].values())
    for ev in later:
        yaw, brow = ev["measurements"]["head_yaw"], ev["measurements"]["brow_height"]
        assert yaw["change"] == pytest.approx(13.0, abs=0.5) and "caution" not in yaw
        assert brow["caution"] == "head_angle_changed" and brow["caution_detail"] == {"head_yaw": pytest.approx(13.0, abs=0.5)}
        assert brow["change"] is not None and brow["state"] == "Limited", "the number stays; its state says read with care"
        assert ev["measurements"]["audio_level"].get("caution") is None
        assert any("head angle differed from the baseline (yaw +13°)" in line for line in ev["narrative"])
    html = reports.to_html(doc)
    assert "head angle differed from baseline" in html


def test_a_covered_face_is_withheld_as_occluded():
    start = 1000.0
    rig = Rig(camera=ScriptedCamera(hidden=lambda T: start + 70 <= T < start + 90), start=start)
    e = rig.live(channels=("camera", "audio"))
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    hit = [ev for ev in doc["events"] if ev["start_s"] < 88 and ev["start_s"] + (ev["duration_s"] or 0) > 72]
    assert hit and any(ev["measurements"]["eye_opening"]["rejections"].get("occluded", 0) > 0.2 for ev in hit)


# ---- found by the simulated interview ---------------------------------------------------------------------
INTERVIEW = {"schema": "argus.template", "id": "asked-aloud", "name": "Asked aloud", "version": 1, "inputs": ["audio"], "steps": [
    {"id": "quiet", "type": "quiet_baseline", "name": "Quiet baseline", "prompt": "Sit quietly", "duration_s": 10.0},
    {"id": "q", "type": "question", "name": "Question", "prompt": "What did you do this morning?", "duration_s": 12.0, "spoken": True},
    {"id": "next", "type": "question", "name": "Follow-up", "prompt": "Anything else?", "duration_s": 6.0, "spoken": True},
    {"id": "rest", "type": "recovery", "name": "Recovery", "prompt": "Return to rest", "duration_s": 6.0}]}


def _asked_aloud(mark: bool):
    """The operator reads the question aloud (0.5-4.0 s into it); the participant answers from 6.0 s and is still talking
    when the next prompt appears."""
    t0 = {}
    talking = lambda T: bool(t0) and (0.5 <= T - t0["q"] < 4.0 or 6.0 <= T - t0["q"] < 14.0)
    rig = Rig(mic=ScriptedMic(voice=talking))
    e = rig.engine
    e.create_session("live", protocol.validate_template(INTERVIEW), seed=3)
    e.open_consent(); e.set_consent(True, ["audio"]); e.start_channel("audio")
    rig.run(2.0); e.begin()
    held = False
    for _ in range(600):
        rig.clock.advance(0.1); e.tick()
        if e.state == "review":
            break
        if e.state == "baseline_review":
            e.baseline_decision("continue")
        ev_ = e.event
        if ev_ and ev_.end is None and ev_.step["id"] == "q":
            t0.setdefault("q", ev_.host_start)
            inside = 0.3 <= ev_.active_s(e.t()) < 4.3
            if mark and inside != held:
                e.operator_voice(inside); held = inside
    assert e.state == "review"
    return e.document()


def test_the_operators_marked_voice_is_not_counted_as_the_participants():
    plain, marked = ev(_asked_aloud(False), "Question"), ev(_asked_aloud(True), "Question")
    assert plain["speech"]["speech_time_s"] == pytest.approx(9.5, abs=0.5), "unmarked, the microphone cannot tell whose voice it is"
    assert plain["speech"]["voice_onset_latency_s"] == pytest.approx(0.5, abs=0.2) and plain["speech"]["operator_voice_s"] == 0
    sp = marked["speech"]
    assert sp["speech_time_s"] == pytest.approx(6.0, abs=0.4) and sp["operator_voice_s"] == pytest.approx(4.0, abs=0.3)
    assert sp["voice_onset_latency_s"] == pytest.approx(6.0, abs=0.3) and sp["latency_after_operator_s"] == pytest.approx(1.7, abs=0.4)
    doc = _asked_aloud(True)
    (a, b), = doc["operator_voice"]
    q = ev(doc, "Question")
    assert a == pytest.approx(q["start_s"] + 0.3, abs=0.15) and b == pytest.approx(q["start_s"] + 4.3, abs=0.15)
    lvl, codes = doc["samples"]["audio_level"], doc["reason_codes"]
    inside = [codes[r] if r is not None else None for t, r in zip(lvl["t"], lvl["r"]) if a + 0.2 < t < b]
    assert inside and set(inside) == {"operator_speaking"}, "live readings over the marked stretch are withheld with that reason"
    assert "operator_speaking" in doc["reasons"] and "Operator voice" in reports.to_html(doc)


def test_voice_carried_over_from_the_previous_prompt_is_not_an_onset():
    follow = ev(_asked_aloud(True), "Follow-up")["speech"]
    assert follow["voice_at_prompt_start"] is True and follow["voice_onset_latency_s"] is None and follow["speech_time_s"] > 1.5
    html = reports.to_html(_asked_aloud(True))
    assert "already speaking" in html and "Voice activity, blinks and pauses per prompt" in html


def test_the_marker_needs_a_running_session_and_releases_itself():
    rig = Rig(mic=ScriptedMic(voice=lambda T: False))
    e = rig.engine
    e.create_session("live", protocol.validate_template(INTERVIEW), seed=3)
    e.open_consent(); e.set_consent(True, ["audio"]); e.start_channel("audio")
    with pytest.raises(EngineError):
        e.operator_voice(True)                                       # device check: nothing is being measured yet
    rig.run(2.0); e.begin(); rig.run(1.0)
    e.operator_voice(True); e.operator_voice(True)
    assert e.snapshot()["operator_voice"] is True and len(e.s.operator_voice) == 1
    e.pause(); assert e.s.operator_voice[-1][1] is not None and e.snapshot()["operator_voice"] is False, "a pause releases it"
    e.resume(); e.operator_voice(True)
    rig.run_until_state("review", "baseline_review")
    if e.state == "baseline_review":                                 # the pause left the quiet baseline short
        assert all(b is not None for _, b in e.s.operator_voice), "the marker does not survive into a review of the baseline"
        e.baseline_decision("continue")
        rig.run_until_state("review")
    assert all(b is not None for _, b in e.s.operator_voice), "and so does the end of the session"
    rig2 = Rig(mic=ScriptedMic(voice=lambda T: False))
    e2 = rig2.engine
    t = copy.deepcopy(INTERVIEW); t["steps"][0]["duration_s"] = 90.0
    e2.create_session("live", protocol.validate_template(t), seed=3)
    e2.open_consent(); e2.set_consent(True, ["audio"]); e2.start_channel("audio")
    rig2.run(2.0); e2.begin(); rig2.run(1.0); e2.operator_voice(True); rig2.run(70.0)
    (a, b), = e2.s.operator_voice
    assert b - a == pytest.approx(60.0, abs=1.0) and any(n["code"] == "operator_voice_released" for n in e2.s.notices), "a forgotten marker lets go"


def test_a_protocol_says_which_prompts_are_too_short_for_a_measurement():
    t = copy.deepcopy(INTERVIEW)
    t["inputs"] = ["pulse", "audio"]
    t["steps"][2]["duration_s"] = 4.0
    short = protocol.validate_template(t).summary()["short_prompts"]
    assert [(x["step"], [m["id"] for m in x["measurements"]]) for x in short] == [("Follow-up", ["pulse_rate"])]
    assert short[0]["measurements"][0]["needs_s"] == 4.5
    assert protocol.validate_template(protocol.BUILTINS["standard"]).summary()["short_prompts"] == []


def test_report_notes_carry_their_time_and_prompt():
    rig = Rig()
    e = rig.demo()
    rig.run(8.0)
    e.annotate("door opened")
    rig.run_until_state("review")
    doc = e.document()
    note = next(x for x in reports.view_model(doc)["annotations"])
    assert note.startswith("Note at 0:0") and "during" in note and note.endswith("door opened")
    csv_text = reports.to_event_csv(doc)
    assert "voice_speaking_time" in csv_text and "blink_count" in csv_text
