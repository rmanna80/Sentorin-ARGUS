"""Import of ARGUS v0.1 JSON reports into the current session document.

v0.1 fields: version, source, consented, units, baseline, events, errors, samples.
Values are carried over unchanged. Anything v0.1 did not record (quality, rejection
reasons, sample counts, a speaking reference) is stored as null with reason "unknown"
rather than guessed. An imported document is review-only and can never start capture.
"""
from __future__ import annotations
import hashlib
import json
import math
import secrets
from . import SESSION_SCHEMA_VERSION, FEATURE_SET_VERSION, __version__
from .features import FEATURES, LEGACY_KEYS, CHANNELS, CHANNEL_LABELS, HOP_S
from .reasons import explain
from .review import LIMITATIONS, OUTCOME_KIND

MAX_EVENTS, MAX_SAMPLES = 500, 200_000
_TYPE_BY_NAME = {"quiet baseline": "quiet_baseline", "neutral speech": "speaking_baseline", "memory cue": "memory_cue",
                 "timed arithmetic": "arithmetic", "recognition": "recognition", "recovery": "recovery"}


def is_v01(data) -> bool:
    return (isinstance(data, dict) and data.get("version") == 1 and "schema" not in data
            and isinstance(data.get("events"), list) and data.get("source") in ("simulated", "live"))


def _f(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _s(v, n=400):
    return None if v is None else str(v)[:n]


def import_v01(data: dict) -> dict:
    if not is_v01(data):
        raise ValueError("not an ARGUS v0.1 report")
    events, samples = data.get("events") or [], data.get("samples") or []
    if len(events) > MAX_EVENTS or len(samples) > MAX_SAMPLES:
        raise ValueError("report is larger than this importer accepts")
    if not all(isinstance(e, dict) for e in events) or not isinstance(samples, list):
        raise ValueError("malformed event")
    simulated = data["source"] == "simulated"
    consented = data.get("consented") if isinstance(data.get("consented"), dict) else None
    chan_sel = {"camera": bool(consented and consented.get("camera")), "audio": bool(consented and consented.get("mic")),
                "pulse": bool(consented and consented.get("serial"))} if not simulated else {c: True for c in CHANNELS}
    base_in = data.get("baseline") if isinstance(data.get("baseline"), dict) else {}
    first_cov = (events[0].get("coverage") if events and isinstance(events[0], dict) else None) or {}

    def unavailable(reason):
        return {"value": None, "baseline": None, "change": None, "z": None, "coverage": None, "valid_s": None, "n": None,
                "window": None, "quality": None, "state": "Unavailable", "reason": reason, "underlying": None, "rejections": {},
                "drift": None, "change_reason": reason,
                "changes": {r: {"baseline": None, "change": None, "z": None, "reason": reason} for r in ("quiet_rest", "neutral_speech")}}

    baselines = {"quiet_rest": {}, "neutral_speech": {}}
    for key, fid in LEGACY_KEYS.items():
        v = _f(base_in.get(key))
        off = None if chan_sel[FEATURES[fid].channel] else "not_selected"
        baselines["quiet_rest"][fid] = {"status": "ok" if v is not None else "unavailable", "value": v, "median": None, "spread": None,
                                        "n": None, "valid_s": None, "coverage": _f(first_cov.get(key)),
                                        "reasons": [] if v is not None else [off or "unknown"], "rejections": {},
                                        "intervals": [[_f(events[0].get("start_s")), None]] if events else []}
        baselines["neutral_speech"][fid] = {"status": "unavailable", "value": None, "reasons": [off or "unknown"],
                                            "note": "v0.1 had no separate speaking reference"}
    ev_docs, tasks = [], []
    for i, e in enumerate(events):
        if not isinstance(e, dict):
            raise ValueError("malformed event")
        name = _s(e.get("name"), 80) or f"Event {i + 1}"
        etype = _TYPE_BY_NAME.get(name.lower(), "prompt")
        avg, cov, chg = (e.get(k) if isinstance(e.get(k), dict) else {} for k in ("avg", "coverage", "change"))
        meas = {}
        for key, fid in LEGACY_KEYS.items():
            if not chan_sel[FEATURES[fid].channel]:
                meas[fid] = unavailable("not_selected")
                continue
            v, c, d = _f(avg.get(key)), _f(cov.get(key)), _f(chg.get(key))
            b = baselines["quiet_rest"][fid]["value"]
            m = unavailable("unknown")
            m.update(value=v, coverage=c, baseline=b, change=d, reason=None if v is not None else "unknown",
                     change_reason=None if d is not None or v is None else "baseline_unavailable",
                     state="Unavailable" if v is None else ("Ready" if (c or 0) >= 0.8 else "Limited"))
            m["changes"]["quiet_rest"] = {"baseline": b, "change": d, "z": None,
                                          "reason": None if d is not None else ("unknown" if v is None else "baseline_unavailable")}
            m["changes"]["neutral_speech"] = {"baseline": None, "change": None, "z": None, "reason": "unknown"}
            meas[fid] = m
        start, dur = _f(e.get("start_s")) or 0.0, _f(e.get("duration_s"))
        status = _s(e.get("reason"), 20) or "unknown"
        ev_docs.append({"index": i, "step_id": f"v01-{i}", "type": etype, "name": name, "kind": "step", "attempt": 0, "channels": None,
                        "prompt": _s(e.get("title")) or "", "guide": "", "markers": [], "spoken": etype == "speaking_baseline",
                        "start_s": round(start, 3), "end_s": None if dur is None else round(start + dur, 3), "duration_s": dur,
                        "scheduled_s": None, "active_s": dur, "pauses": [], "status": status, "comparison_baseline": "quiet_rest",
                        "measurements": meas, "speech": None, "blinks": {"count": None, "per_min": None, "reason": "unknown"},
                        "narrative": []})
        if isinstance(e.get("options"), list):
            ans = _s(e.get("answer"), 60)
            tasks.append({"event_index": i, "step_id": f"v01-{i}", "name": name, "type": etype,
                          "outcome_kind": OUTCOME_KIND.get(etype, "response"), "prompt": _s(e.get("title")) or "",
                          "options_displayed": [_s(o, 60) for o in e["options"][:8]], "answer": ans,
                          "correct_answer": _s(e.get("expected"), 60),
                          "correct": e.get("correct") if isinstance(e.get("correct"), bool) else None,
                          "latency_s": _f(e.get("latency_s")),
                          "status": "answered" if ans is not None else ("no_response" if status == "finished" else status)})
    series = {}
    for key, fid in LEGACY_KEYS.items():
        t, v = [], []
        for row in samples:
            if isinstance(row, dict) and _f(row.get("t")) is not None:
                t.append(round(row["t"], 3))
                v.append(_f(row.get(key)))
        if any(x is not None for x in v):
            series[fid] = {"t": t, "v": v, "q": [None] * len(t), "r": [None] * len(t)}
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    notices = [{"t": None, "level": "warning", "code": "v0.1", "channel": None, "message": _s(x.get("msg"), 300) or "",
                "at_utc": _s(x.get("at"), 40)} for x in (data.get("errors") or []) if isinstance(x, dict)][:200]
    used = {"unknown", "not_selected", "baseline_unavailable"}
    return {
        "schema": "argus.session", "schema_version": SESSION_SCHEMA_VERSION, "app_version": __version__,
        "feature_set_version": "v0.1", "imported_with_feature_set": FEATURE_SET_VERSION,
        "origin": {"format": "argus-v0.1", "version": 1, "source": data["source"], "sha256": hashlib.sha256(raw).hexdigest(),
                   "units": data.get("units") if isinstance(data.get("units"), dict) else "unknown"},
        "session": {"id": secrets.token_hex(8), "pseudonym": "unknown", "source_mode": "imported", "simulated": simulated,
                    "scenario": None, "created_utc": (consented or {}).get("at") or "unknown", "state": "review",
                    "template": {"id": "v0.1-fixed", "name": "v0.1 fixed session", "seed": "unknown"},
                    "label": "Imported v0.1 report" + (" — SIMULATED" if simulated else "")},
        "consent": None if simulated else {"agreed": True if consented else "unknown", "at_utc": (consented or {}).get("at") or "unknown",
                                           "channels": [c for c in CHANNELS if chan_sel[c]], "transcription": False,
                                           "persistence": "unknown", "raw_recording": False, "version": 1},
        "timebase": {"clock": "page performance clock (v0.1)", "origin": "session launch", "unit": "seconds", "hop_s": 0.1,
                     "uncertainty": "unknown"},
        "devices": "unknown",
        "features": {fid: {"label": FEATURES[fid].label, "unit": FEATURES[fid].unit, "channel": FEATURES[fid].channel,
                           "precision": FEATURES[fid].precision, "algorithm": "v0.1 (see v0.1 README)", "enabled": True,
                           "window_s": 8.0 if fid == "pulse_rate" else 0.1, "hop_s": 0.1}
                     for fid in LEGACY_KEYS.values()},
        "channels": {c: {"label": CHANNEL_LABELS[c], "selected": chan_sel[c], "reason": None if chan_sel[c] else "not_selected"} for c in CHANNELS},
        "baselines": baselines, "events": ev_docs, "task_results": tasks, "annotations": [], "notices": notices,
        "samples": series, "reason_codes": [], "reasons": {c: explain(c) for c in used},
        "limitations": LIMITATIONS + ["Imported from v0.1: quality, rejection reasons and sample counts were not recorded and are shown as unknown."],
        "model": {"enabled": False, "status": "No combined or learned score is included."},
    }
