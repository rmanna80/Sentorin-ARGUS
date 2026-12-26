"""Templates, exports, v0.1 import, encrypted history and the disabled fusion module."""
import copy
import csv
import io
import json
import sqlite3
from pathlib import Path
import pytest
from pypdf import PdfReader
from argus import fusion, protocol, reports, v01
from argus.features import FEATURES, LEGACY_KEYS
from argus.storage import HistoryStore, HistoryUnavailable, MemoryKeyProvider, compare_sessions
from support import Rig, ev

FIX = Path(__file__).parent / "fixtures"


def base():
    return copy.deepcopy(protocol.BUILTINS["standard"])


def demo_doc(scenario="clean", seed=7):
    rig = Rig()
    d = rig.demo(scenario=scenario, seed=seed)
    rig.run_until_state("review")
    return d.document()


# ---- templates -------------------------------------------------------------------------------------------
def test_builtins_match_the_brief():
    s = {k: protocol.validate_template(v).summary() for k, v in protocol.BUILTINS.items()}
    assert s["demo-short"]["estimated_duration_s"] == 35.0 and s["standard"]["estimated_duration_s"] == 130.0
    std = protocol.validate_template(protocol.BUILTINS["standard"])
    assert [(x.type, x.duration_s) for x in std.steps] == [("quiet_baseline", 60), ("speaking_baseline", 15), ("memory_cue", 5),
                                                           ("arithmetic", 15), ("recognition", 15), ("recovery", 20)]
    assert std.steps[1].baseline == "neutral_speech" and std.steps[3].baseline == "quiet_rest"
    assert "effort_rating" in [x.type for x in protocol.validate_template(protocol.BUILTINS["practice"]).steps]


@pytest.mark.parametrize("mutate,needle", [
    (lambda t: t["steps"][0].update(prompt="<script>alert(1)</script>"), "markup"),
    (lambda t: t["steps"][0].update(guide="<img src=x onerror=alert(1)>"), "markup"),
    (lambda t: t["steps"][0].update(name="javascript:run()"), "markup"),
    (lambda t: t["steps"][0].update(prompt="bell\x07"), "control"),
    (lambda t: t["steps"][0].update(id="../../evil"), "id"),
    (lambda t: t.update(id="C:\\Windows\\x"), "id"),
    (lambda t: t["steps"][0].update(duration_s=0), "duration_s"),
    (lambda t: t["steps"][0].update(duration_s=999999), "duration_s"),
    (lambda t: t["steps"][0].update(duration_s="60"), "duration_s"),
    (lambda t: t["steps"][3].update(transitions=[{"on": "correct", "goto": "quiet"}]), "only jump forward"),
    (lambda t: t["steps"][3].update(transitions=[{"on": "correct", "goto": "sum"}]), "only jump forward"),
    (lambda t: t["steps"][3].update(transitions=[{"on": "correct", "goto": "nowhere"}]), "does not exist"),
    (lambda t: t["steps"][0].update(script="fetch('http://x')"), "script"),
    (lambda t: t.update(on_load="x"), "on_load"),
    (lambda t: t["steps"].append(dict(t["steps"][0])), "unique"),
    (lambda t: t["steps"][4]["generator"].update(cue="recovery"), "earlier memory_cue"),
    (lambda t: t["steps"][4]["generator"].update(alternatives=9), "alternatives"),
    (lambda t: t["steps"][0].update(options=["a", "b"], correct="c"), "not one of the options"),
    (lambda t: t.update(steps=[]), "steps"),
    (lambda t: t.update(steps=[dict(t["steps"][0], id=f"s{i}", duration_s=1800.0) for i in range(5)]), "two hours"),
    (lambda t: t.update(version=7), "version"),
])
def test_invalid_templates_are_rejected_with_a_reason(mutate, needle):
    t = base()
    mutate(t)
    with pytest.raises(ValueError) as err:
        protocol.validate_template(t)
    assert needle in str(err.value)


def test_template_store_roundtrip_readonly_builtins_and_safe_paths(tmp_path):
    store = protocol.TemplateStore(tmp_path)
    t = base()
    t.update(id="my-session", name="My session")
    t["steps"][0]["duration_s"] = 45
    assert store.save(t).summary()["estimated_duration_s"] == 115.0
    assert [x["id"] for x in store.list() if not x["builtin"]] == ["my-session"] and store.get("my-session").steps[0].duration_s == 45
    assert list(tmp_path.iterdir()) == [tmp_path / "my-session.json"]
    with pytest.raises(ValueError):
        store.save(base())                                              # "standard" is built in
    for bad in ("../x", "a/b", "", "x" * 50):
        with pytest.raises((ValueError, KeyError)):
            store.get(bad)
    (tmp_path / "broken.json").write_text("{not json")
    assert next(x for x in store.list() if x["id"] == "broken")["invalid"]
    store.delete("my-session")
    assert not (tmp_path / "my-session.json").exists()
    with pytest.raises(ValueError):
        protocol.validate_template([1, 2])


def test_resolution_is_seeded_logged_and_counterbalanced():
    t = base()
    t["steps"] += [{"id": "cue2", "type": "memory_cue", "name": "Cue 2", "duration_s": 5.0, "generator": {"kind": "cue"}},
                   {"id": "rec2", "type": "recognition", "name": "Recognition 2", "prompt": "Which?", "duration_s": 10.0,
                    "generator": {"kind": "recognition", "cue": "cue2", "alternatives": 3}},
                   {"id": "cue3", "type": "memory_cue", "name": "Cue 3", "duration_s": 5.0, "generator": {"kind": "cue"}},
                   {"id": "rec3", "type": "recognition", "name": "Recognition 3", "prompt": "Which?", "duration_s": 10.0,
                    "generator": {"kind": "recognition", "cue": "cue3", "alternatives": 3}}]
    tpl = protocol.validate_template(t)
    a, b, c = protocol.resolve(tpl, 99), protocol.resolve(tpl, 99), protocol.resolve(tpl, 100)
    assert a == b and a != c
    recs = [s for s in a if s["type"] == "recognition"]
    for r, cue_id in zip(recs, ("cue", "cue2", "cue3")):
        cue = next(s for s in a if s["id"] == cue_id)
        assert r["correct"] == cue["prompt"] == cue["generated"]["target"]
        assert r["options"][r["generated"]["target_position"]] == r["correct"] and len(set(r["options"])) == len(r["options"])
        assert 4 <= len(r["options"]) <= 6, "one shown item among 3-5 alternatives"
    assert recs[2]["generated"]["target_position"] == (recs[1]["generated"]["target_position"] + 1) % 4, "position rotates across blocks"
    s = next(x for x in a if x["type"] == "arithmetic")
    assert str(s["generated"]["a"] + s["generated"]["b"]) == s["correct"] and s["correct"] in s["options"]


def test_forward_branching_is_followed_and_logged():
    t = base()
    t["id"] = "branch"
    t["steps"][3]["transitions"] = [{"on": "correct", "goto": "recovery"}]
    rig = Rig()
    e = rig.engine
    e.create_session("demo", protocol.validate_template(t), seed=1)
    e.begin()
    rig.run_until_state("review")
    assert [x["step_id"] for x in e.document()["events"]] == ["quiet", "speech", "cue", "sum", "recovery"]
    assert "Timed arithmetic: on correct → recovery" in protocol.validate_template(t).summary()["branching"]


# ---- exports ---------------------------------------------------------------------------------------------
def test_formula_injection_and_markup_are_neutralised_in_every_export():
    t = copy.deepcopy(protocol.BUILTINS["demo-short"])
    t["steps"][3] = {"id": "sum", "type": "question", "name": "=HYPERLINK(\"http://x\")", "prompt": "+1+1 & <b>bold</b>".replace("<b>", "‹").replace("</b>", "›"),
                     "duration_s": 7.0, "options": ["=cmd|' /C calc'!A0", "@SUM(1)", "-2", "fine"], "correct": "fine"}
    rig = Rig()
    e = rig.engine
    e.create_session("demo", protocol.validate_template(t), seed=1, pseudonym="=EVIL()")
    e.begin()
    rig.run(16.5, answer=False)
    e.respond("=cmd|' /C calc'!A0")
    e.annotate("<script>alert('x')</script> +formula")
    rig.run_until_state("review")
    doc = e.document()
    for text in (reports.to_event_csv(doc), reports.to_v01_csv(doc)):
        for row in csv.reader(io.StringIO(text)):
            for cell in row:
                if cell and cell[0] in "=+-@\t\r":
                    float(cell)                                          # only genuine numbers may start this way
    rows = list(csv.DictReader(io.StringIO(reports.to_event_csv(doc))))
    hit = next(r for r in rows if r["answer"])
    assert hit["answer"] == "'=cmd|' /C calc'!A0" and hit["event"].startswith("'=HYPERLINK") and hit["pseudonym"] == "'=EVIL()"
    neg = [r for r in rows if r["change"].startswith("-")]
    assert neg and all(float(r["change"]) < 0 for r in neg), "negative changes stay numeric"
    html = reports.to_html(doc)
    assert "<script>alert" not in html and "&lt;script&gt;alert" in html
    text = " ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(reports.to_pdf(doc))).pages)
    assert "alert('x')" in text and "SIMULATED SESSION" in text
    assert json.loads(reports.to_json(doc))["annotations"][0]["text"].startswith("<script>")


def test_numbers_agree_across_json_csv_legacy_csv_html_and_pdf():
    doc = demo_doc()
    j = json.loads(reports.to_json(doc))
    rows = list(csv.DictReader(io.StringIO(reports.to_event_csv(doc))))
    legacy = list(csv.DictReader(io.StringIO(reports.to_v01_csv(doc))))
    html = reports.to_html(doc)
    pages = PdfReader(io.BytesIO(reports.to_pdf(doc))).pages
    pdf = " ".join(" ".join((p.extract_text() or "").split()) for p in pages)
    assert all("SIMULATED SESSION" in (p.extract_text() or "") for p in pages), "every page is labelled"
    legacy_col = {"pulse_rate": "pulse_delta_bpm", "eye_opening": "eye_delta", "mouth_opening": "mouth_delta", "audio_level": "audio_delta_db"}
    checked = 0
    for x in j["events"]:
        for fid, m in x["measurements"].items():
            r = next(r for r in rows if r["event"] == x["name"] and r["feature"] == fid)
            assert r["value"] == ("" if m["value"] is None else repr(round(m["value"], 4)))
            assert r["change"] == ("" if m["change"] is None else repr(round(m["change"], 4)))
            assert float(r["coverage"]) == m["coverage"] and r["unit"] == FEATURES[fid].unit
            if fid in legacy_col and x["type"] not in ("quiet_baseline", "speaking_baseline") and m["change"] is not None:
                lrow = next(r for r in legacy if r["event"] == x["name"])
                assert float(lrow[legacy_col[fid]]) == m["changes"]["quiet_rest"]["change"]
                shown = reports._fmt(m["change"], fid, True)
                assert shown in html and shown in pdf
                checked += 1
    assert checked >= 12
    for line in ev(j, "Timed arithmetic")["narrative"]:
        assert line in pdf.replace("Timed arithmetic. ", "") or line[:40] in pdf
    no_samples = json.loads(reports.to_json(doc, include_samples=False))
    assert "samples" not in no_samples and no_samples["events"] == j["events"]


# ---- v0.1 import -----------------------------------------------------------------------------------------
def test_real_v01_export_imports_with_values_unchanged_and_gaps_marked_unknown():
    src = json.loads((FIX / "v01-demo-export.json").read_text())
    assert set(src) == {"version", "source", "consented", "units", "baseline", "events", "errors", "samples"}
    doc = v01.import_v01(src)
    assert doc["session"]["source_mode"] == "imported" and doc["session"]["simulated"] is True
    assert doc["origin"]["format"] == "argus-v0.1" and doc["origin"]["source"] == "simulated" and len(doc["origin"]["sha256"]) == 64
    assert doc["origin"]["units"] == src["units"]
    for key, fid in LEGACY_KEYS.items():
        assert doc["baselines"]["quiet_rest"][fid]["value"] == src["baseline"][key]
        assert doc["baselines"]["neutral_speech"][fid]["status"] == "unavailable"
        assert doc["samples"][fid]["v"] == [s.get(key) for s in src["samples"]] and len(doc["samples"][fid]["t"]) == len(src["samples"])
        for a, b in zip(src["events"], doc["events"]):
            m = b["measurements"][fid]
            assert (m["value"], m["coverage"], m["change"]) == (a["avg"][key], a["coverage"][key], a["change"][key])
            assert m["n"] is None and m["quality"] is None and m["window"] is None, "not recorded in v0.1 -> unknown, never guessed"
    assert [x["name"] for x in doc["events"]] == [x["name"] for x in src["events"]]
    assert [(t["answer"], t["correct"], t["latency_s"]) for t in doc["task_results"]] == \
        [(x["answer"], x["correct"], x["latency_s"]) for x in src["events"] if "options" in x]
    assert doc["session"]["pseudonym"] == "unknown" and doc["devices"] == "unknown"
    # the compatibility export reproduces v0.1's own CSV for the same session
    ours = list(csv.reader(io.StringIO(reports.to_v01_csv(doc))))
    theirs = list(csv.reader(io.StringIO((FIX / "v01-demo-export.csv").read_text())))
    assert ours[0] == theirs[0] and len(ours) == len(theirs)
    for a, b in zip(ours[1:], theirs[1:]):
        assert a[0] == b[0] and a[1] == b[1] and a[8:] == b[8:]
        for x, y in zip(a[2:8], b[2:8]):
            assert (x == "" and y == "") or float(x) == pytest.approx(float(y), abs=5e-5)
    assert "SIMULATED SESSION" in reports.to_html(doc) and reports.to_pdf(doc)[:4] == b"%PDF"


def test_v01_import_handles_live_partial_and_hostile_files():
    src = json.loads((FIX / "v01-demo-export.json").read_text())
    live = copy.deepcopy(src)
    live.update(source="live", consented={"at": "2026-12-01T10:00:00.000Z", "camera": False, "mic": True, "serial": False},
                errors=[{"at": "2026-12-01T10:01:00.000Z", "msg": "<img src=x onerror=1> Insufficient baseline"}])
    live["baseline"]["hr"] = None
    live["events"] = live["events"][:3]
    live["events"][2]["reason"] = "ended"
    for e in live["events"]:
        e["avg"]["hr"] = None
        e["change"]["hr"] = None
    doc = v01.import_v01(live)
    assert doc["session"]["simulated"] is False and doc["consent"]["channels"] == ["audio"] and doc["consent"]["at_utc"].startswith("2026-12-01")
    assert doc["channels"]["camera"]["selected"] is False and doc["events"][0]["measurements"]["eye_opening"]["reason"] == "not_selected"
    assert doc["events"][2]["status"] == "ended" and doc["consent"]["persistence"] == "unknown"
    assert "<img" not in reports.to_html(doc) and "&lt;img" in reports.to_html(doc)
    for bad in ({}, {"version": 1}, {"version": 2, "source": "live", "events": []}, {"version": 1, "source": "other", "events": []},
                {"version": 1, "source": "live", "events": "x"}, [1]):
        assert not v01.is_v01(bad)
    with pytest.raises(ValueError):
        v01.import_v01({"version": 1, "source": "live", "events": [1]})
    with pytest.raises(ValueError):
        v01.import_v01({"version": 1, "source": "live", "events": [{}] * 501})
    odd = v01.import_v01({"version": 1, "source": "live", "events": [{"name": 5, "avg": "x", "start_s": "NaN", "options": [1, 2]}], "samples": [3, {"t": "x"}]})
    assert odd["events"][0]["measurements"]["pulse_rate"]["value"] is None and odd["samples"] == {}


# ---- encrypted history -----------------------------------------------------------------------------------
def live_doc(persistence=True, bpm=70.0, channels=("camera", "audio"), template="practice"):
    rig = Rig()
    e = rig.live(channels=channels, template=template, persistence=persistence)
    e.begin()
    rig.run_until_state("review")
    return e.document()


def test_history_is_encrypted_searchable_deletable_and_keeps_demo_out_of_live_history(tmp_path):
    store = HistoryStore(tmp_path / "h.db", MemoryKeyProvider())
    assert store.status()["available"] and store.status()["cipher"] == "AES-256-GCM per session"
    a = live_doc()
    a["session"]["pseudonym"] = "P-ALPHA7"
    sid = store.save(a)
    demo_id = store.save(demo_doc())
    raw = (tmp_path / "h.db").read_bytes()
    for needle in (b"P-ALPHA7", b"Quiet baseline", b"audio_level", b"practice", a["session"]["id"].encode()):
        assert needle not in raw, "nothing readable on disk, including the search index"
    listed = store.list()
    assert [m["id"] for m in listed] == [sid] and listed[0]["pseudonym"] == "P-ALPHA7" and listed[0]["source_mode"] == "live"
    assert {m["id"] for m in store.list(include_simulated=True)} == {sid, demo_id}
    assert next(m for m in store.list(include_simulated=True) if m["id"] == demo_id)["simulated"] is True
    assert [m["id"] for m in store.list("alpha")] == [sid] and store.list("nomatch") == [] and [m["id"] for m in store.list("practice")] == [sid]
    got = store.get(sid)
    assert got["events"] == a["events"] and got["session"]["history_id"] == sid
    with pytest.raises(PermissionError):
        store.save(live_doc(persistence=False))                          # no consent to persist -> refused
    wrong = HistoryStore(tmp_path / "h.db", MemoryKeyProvider())
    assert wrong.list(include_simulated=True) == [{"id": demo_id, "unreadable": True}, {"id": sid, "unreadable": True}] or \
        all(m.get("unreadable") for m in wrong.list(include_simulated=True))
    with pytest.raises(Exception):
        wrong.get(sid)
    with sqlite3.connect(tmp_path / "h.db") as db:                       # tampering is detected, not silently accepted
        db.execute("UPDATE sessions SET doc = substr(doc, 1, length(doc) - 1) || x'00' WHERE id = ?", (demo_id,))
    with pytest.raises(Exception):
        store.get(demo_id)
    assert store.delete(sid) and not store.delete(sid) and store.list() == []
    with pytest.raises(KeyError):
        store.get(sid)
    assert store.purge_older_than(0) == 0 and store.purge_older_than(30) == 0


def test_memory_only_mode_stays_usable_without_secure_storage(tmp_path):
    store = HistoryStore(tmp_path / "h.db", None)
    assert not store.available and "memory" in store.status()["reason"] and not (tmp_path / "h.db").exists()
    with pytest.raises(HistoryUnavailable):
        store.save(demo_doc())
    assert demo_doc()["events"]                                         # sessions still run and export


def test_only_compatible_sessions_are_compared_and_the_reason_is_given():
    a, b = live_doc(), live_doc()
    ok = compare_sessions(a, b)
    assert ok["comparable"] and ok["same_protocol"] and ok["features"]["audio_level"]["compatible"]
    assert ok["features"]["pulse_rate"]["compatible"] is False and "baseline is missing" in " ".join(ok["features"]["pulse_rate"]["why_not"])
    assert next(r for r in ok["rows"] if r["name"] == "Timed arithmetic")["cells"]["audio_level"]["a"] is not None
    mixed = compare_sessions(a, demo_doc())
    assert not mixed["comparable"] and "simulated" in mixed["blockers"][0] and not any(f["compatible"] for f in mixed["features"].values())
    c = copy.deepcopy(b)
    c["feature_set_version"] = "older"
    c["features"]["audio_level"]["unit"] = "dB SPL"
    c["devices"]["camera"]["adapter"] = "other-camera"
    diff = compare_sessions(a, c)
    assert "units differ" in " ".join(diff["features"]["audio_level"]["why_not"])
    assert "different feature versions" in " ".join(diff["features"]["eye_opening"]["why_not"])
    assert "different devices" in " ".join(diff["features"]["eye_opening"]["why_not"])


# ---- fusion (disabled) -----------------------------------------------------------------------------------
def test_fusion_weights_abstention_and_forbidden_targets():
    assert fusion.REGISTRY == {}, "no target is validated, so nothing is registered"
    t = fusion.Target("reported_effort", "participant-reported task effort (1-7)", "rating",
                      frozenset({frozenset({"pulse", "audio"}), frozenset({"pulse"})}), "test-0")
    E = lambda m, v, sqi=1.0, cov=1.0, cal=True, tgt="reported_effort": fusion.Estimate(m, v, sqi, cov, cal, tgt, (0.0, 15.0))
    r = fusion.combine(t, [E("pulse", 4.0, 0.9), E("audio", 2.0, 0.3)])
    assert r.weights == pytest.approx({"pulse": 0.75, "audio": 0.25}) and sum(r.weights.values()) == pytest.approx(1.0)
    assert r.value == pytest.approx(3.5) and not r.abstained and r.calibrated_probability is False
    assert fusion.combine(t, [E("pulse", 4.0), E("audio", 2.0)], "equal").value == 3.0
    r = fusion.combine(t, [E("pulse", 4.0), E("audio", None), E("camera", 5.0, cov=0.2)])       # invalid inputs removed before normalising
    assert r.weights == {"pulse": 1.0} and r.value == 4.0 and r.excluded == {"audio": "unavailable", "camera": "insufficient_coverage"}
    assert fusion.combine(t, [E("audio", 2.0)]).reason == "combination_not_validated"
    assert fusion.combine(t, [E("pulse", None), E("audio", 1.0, cal=False)]).reason == "insufficient_signal"
    assert fusion.combine(t, [E("pulse", 4.0, tgt="familiarity")]).excluded == {"pulse": "different_target"}
    mism = fusion.combine(t, [E("pulse", 4.0), fusion.Estimate("audio", 2.0, 1, 1, True, "reported_effort", (0.0, 5.0))])
    assert mism.abstained and mism.reason == "incompatible_windows" and mism.log()["abstention_reason"] == "incompatible_windows"
    for name in ("truth_score", "deception", "concealed knowledge", "guilt", "suspicion rank", "lie index", "intent",
                 "emotion", "anger_score", "fear", "nervousness", "anxiety", "happiness", "surprise", "mood"):
        with pytest.raises(ValueError):
            fusion.define_target(fusion.Target(name, name, "", frozenset(), "x"))
    assert fusion.REGISTRY == {}


def test_item_series_shows_each_item_alone_with_its_own_onset_and_keeps_shown_status_apart():
    t = base()
    t["id"] = "series"
    t["steps"][4] = {"id": "items", "type": "item_series", "name": "Item", "duration_s": 6.0, "generator": {"kind": "series", "cue": "cue", "alternatives": 3}}
    tpl = protocol.validate_template(t)
    assert tpl.summary()["estimated_duration_s"] == 130 - 15 + 4 * 6
    steps = protocol.resolve(tpl, 5)
    items = [s for s in steps if s["type"] == "item"]
    cue = next(s for s in steps if s["type"] == "memory_cue")
    assert [s["id"] for s in items] == ["items-1", "items-2", "items-3", "items-4"] and len({s["prompt"] for s in items}) == 4
    assert [s["generated"]["was_shown"] for s in items].count(True) == 1
    assert next(s for s in items if s["generated"]["was_shown"])["prompt"] == cue["prompt"]
    assert all(s["options"] is None and s["duration_s"] == 6.0 for s in items)
    for bad, needle in [({"transitions": [{"on": "skipped", "goto": "recovery"}]}, "no options or branches"), ({"generator": None}, "needs a series generator"),
                        ({"generator": {"kind": "series", "cue": "recovery"}}, "earlier memory_cue")]:
        broken = base()
        broken["steps"][4] = {**t["steps"][4], **bad}
        if bad.get("generator", 1) is None:
            del broken["steps"][4]["generator"]
        with pytest.raises(ValueError) as err:
            protocol.validate_template(broken)
        assert needle in str(err.value)
    rig = Rig()
    e = rig.engine
    e.create_session("demo", tpl, seed=5)
    e.begin()
    rig.run_until_state("review")
    doc = e.document()
    series = doc["item_series"]
    assert [x["position"] for x in series] == [0, 1, 2, 3] and sum(x["was_shown"] for x in series) == 1
    onsets = [x["onset_s"] for x in series]
    assert onsets == sorted(onsets) and all(b - a == pytest.approx(6.0, abs=0.11) for a, b in zip(onsets, onsets[1:]))
    for x in series:
        ev_ = doc["events"][x["event_index"]]
        assert ev_["start_s"] == x["onset_s"] and ev_["prompt"] == x["item"] and ev_["measurements"]["eye_opening"]["change"] is not None
    assert "was_shown" not in json.dumps(doc["events"]) and "was_shown" not in json.dumps(doc["samples"])
    assert doc["task_results"][-1]["type"] != "item", "items shown alone ask for no answer"


EMOTION_WORDS = ("emotion", "angry", "anger", "afraid", "fear", "happy", "happiness", "sadness", "surprise", "disgust", "contempt",
                 "nervous", "anxious", "anxiety", "mood", "stressed", "smile", "frown", "scowl")


def test_facial_movement_is_reported_as_movement_and_never_named_as_a_feeling():
    """The movement measures exist in every surface, and no surface attaches a feeling or an expression name to them."""
    moves = ("brow_height", "mouth_width", "lip_height", "jaw_drop", "gaze_h", "gaze_v", "head_motion")
    for fid in moves:
        spec = FEATURES[fid]
        assert spec.enabled and spec.channel == "camera"
        assert not any(w in (spec.label + " " + spec.algorithm).lower() for w in EMOTION_WORDS), fid
    rig = Rig()
    e = rig.demo()
    rig.run_until_state("review")
    doc = e.document()
    step = ev(doc, "Timed arithmetic")
    for fid in moves:
        m = step["measurements"][fid]
        assert m["value"] is not None and m["baseline"] is not None and m["change"] is not None, (fid, m)
        assert doc["baselines"]["quiet_rest"][fid]["status"] == "ok", fid
    names = json.dumps([doc["features"], doc["baselines"], [e["measurements"] for e in doc["events"]], doc["signal_summary"]]).lower()
    html = reports.to_html(doc).lower()
    pdf = " ".join(pg.extract_text() for pg in PdfReader(io.BytesIO(reports.to_pdf(doc))).pages).lower()
    for w in EMOTION_WORDS:
        assert w not in names, w
        assert w not in pdf and w not in html, w
    assert "brow height" in html and "brow height" in pdf
