"""Baselines, per-event comparisons and the session document.

One function builds the whole document, and every surface (live table, review charts,
JSON, CSV, PDF, saved history) reads from it, so the same number cannot differ between
them. Task results live in their own section and are never mixed into measurements.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from statistics import mean, median
from . import SESSION_SCHEMA_VERSION, FEATURE_SET_VERSION, __version__
from .features import FEATURES, ENABLED, HOP_S, CHANNELS, CHANNEL_LABELS, by_channel
from .reasons import explain, recover

MIN_WINDOW_OVERLAP = 0.5      # a windowed estimate belongs to the prompt that holds most of its window
MIN_EVENT_COVERAGE = 0.5      # v0.1's rule: at least half of the scheduled samples
MIN_EVENT_SAMPLES = 4
Z_MIN_SAMPLES = 20
KEY_FEATURES = {"pulse": ["pulse_rate"], "camera": ["eye_opening", "mouth_opening"], "audio": ["audio_level"]}
REFERENCES = ("quiet_rest", "neutral_speech")
REFERENCE_LABELS = {"quiet_rest": "quiet rest", "neutral_speech": "neutral speech"}
OUTCOME_KIND = {"arithmetic": "task_performance", "challenge": "task_performance", "recognition": "recognition",
                "question": "direct_question", "effort_rating": "self_reported_effort",
                "familiarity_rating": "self_reported_familiarity"}


@dataclass
class Sample:
    t: float
    feature: str
    value: float | None
    quality: float
    reasons: tuple
    t0: float
    t1: float


@dataclass
class Event:
    index: int
    step_index: int
    step: dict
    kind: str = "step"                    # step | baseline_retry | baseline_extend
    channels: list | None = None          # retry/extend: the channels being re-measured
    attempt: int = 0
    start: float = 0.0
    end: float | None = None
    host_start: float = 0.0
    status: str = "running"               # running | finished | skipped | ended
    pauses: list = field(default_factory=list)
    answer: str | None = None
    latency_s: float | None = None
    speech: dict | None = None
    duration_s: float = 0.0               # scheduled duration for this run of the step

    def active(self, now: float | None = None) -> list[tuple[float, float]]:
        end = self.end if self.end is not None else now
        out, cur = [], self.start
        for p0, p1 in self.pauses:
            p1 = end if p1 is None else p1
            if p0 > cur:
                out.append((cur, p0))
            cur = max(cur, p1)
        if end is not None and end > cur:
            out.append((cur, end))
        return out

    def active_s(self, now: float | None = None) -> float:
        return sum(b - a for a, b in self.active(now))


def _overlap(t0: float, t1: float, spans) -> float:
    return sum(max(0.0, min(t1, b) - max(t0, a)) for a, b in spans)


def attribute(samples: list[Sample], events: list[Event], now: float | None = None) -> dict[tuple[int, str], list[Sample]]:
    """Assigns a sample to the event in which its window ENDS, provided at least half of the
    window lies inside that event's active time. Windows that end after the prompt are never
    borrowed, so an event's numbers are final the moment it completes."""
    spans = [(e, e.active(now)) for e in events]
    out: dict[tuple[int, str], list[Sample]] = {}
    for s in samples:
        for e, sp in spans:
            if any(a < s.t1 <= b + 1e-9 for a, b in sp):
                if _overlap(s.t0, s.t1, sp) >= MIN_WINDOW_OVERLAP * (s.t1 - s.t0) - 1e-9:
                    out.setdefault((e.index, s.feature), []).append(s)
                break
    return out


def expected_count(spec, active_s: float) -> int:
    """How many grid estimates a prompt of this length can hold for this feature's window."""
    return max(0, int((active_s - MIN_WINDOW_OVERLAP * spec.window_s) / HOP_S + 1e-6))


def _stats(spec, samples: list[Sample], active_s: float, expected: int | None = None) -> dict:
    attainable = expected_count(spec, active_s) if expected is None else expected
    expected = max(1, attainable)
    valid = [s for s in samples if s.value is not None]
    n = len(valid)
    tally: dict[str, int] = {}
    for s in samples:
        if s.value is None:
            for r in s.reasons[:1] or ("unknown",):
                tally[r] = tally.get(r, 0) + 1
    if not samples:
        tally["event_shorter_than_window" if attainable < MIN_EVENT_SAMPLES else "stale"] = expected
    vals = [s.value for s in valid]
    return {
        "n": n, "expected": expected, "attainable": attainable, "valid_s": round(min(active_s, n * HOP_S), 2),
        "coverage": round(min(1.0, n / expected), 3),
        "mean": mean(vals) if vals else None, "median": median(vals) if vals else None,
        "spread": 1.4826 * median([abs(v - median(vals)) for v in vals]) if vals else None,
        "quality": round(mean(s.quality for s in valid), 3) if valid else None,
        "window": [round(min(s.t0 for s in valid), 3), round(max(s.t1 for s in valid), 3)] if valid else None,
        "rejections": {k: round(min(1.0, v / max(expected, len(samples))), 3) for k, v in sorted(tally.items(), key=lambda kv: -kv[1])},
    }


def _r(v, p):
    return None if v is None else round(v, p)


class BaselineManager:
    """Per-reference, per-feature baselines. Retrying one channel leaves the others untouched."""
    def __init__(self):
        self.sources: dict[str, dict[str, list[int]]] = {r: {} for r in REFERENCES}   # reference -> feature -> event indices
        self.entries: dict[str, dict[str, dict]] = {r: {} for r in REFERENCES}

    def register(self, reference: str, event: Event, feature_ids: list[str]):
        for fid in feature_ids:
            src = self.sources[reference].setdefault(fid, [])
            if event.kind == "baseline_retry":
                src.clear()
            src.append(event.index)

    def compute(self, reference: str, events: list[Event], attributed: dict, selected: dict[str, str]):
        """selected: channel -> None when usable, or a reason code when the channel is not part of the session."""
        by_index = {e.index: e for e in events}
        for spec in ENABLED:
            off = selected.get(spec.channel)
            if off:
                self.entries[reference][spec.id] = {"status": "unavailable", "value": None, "reasons": [off]}
                continue
            idx = self.sources[reference].get(spec.id, [])
            evs = [by_index[i] for i in idx if i in by_index]
            if not evs:
                self.entries[reference][spec.id] = {"status": "unavailable", "value": None, "reasons": ["baseline_unavailable"]}
                continue
            samples = [s for e in evs for s in attributed.get((e.index, spec.id), [])]
            active = sum(e.active_s() for e in evs)
            scheduled = sum(e.duration_s for e in evs)
            st = _stats(spec, samples, active, sum(expected_count(spec, e.active_s()) for e in evs))
            need_valid = min(spec.base_min_valid_s, 0.5 * max(0.0, scheduled - MIN_WINDOW_OVERLAP * spec.window_s * len(evs)))
            fails = []
            if active < 0.5 * scheduled:
                fails.append("baseline_insufficient_time")
            if st["n"] < spec.base_min_samples or st["valid_s"] < need_valid - 1e-9:
                fails.append("baseline_insufficient_samples")
            if st["coverage"] < spec.base_min_coverage:
                fails.append("baseline_low_coverage")
            if not fails and spec.base_max_spread is not None and st["spread"] is not None and st["spread"] > spec.base_max_spread:
                fails.append("baseline_unstable")
            ok = not fails
            self.entries[reference][spec.id] = {
                "status": "ok" if ok else "insufficient",
                "value": _r(st["mean"], 4) if ok else None,
                "median": _r(st["median"], 4) if ok else None,
                "spread": _r(st["spread"], 4) if ok else None,
                "observed_mean": _r(st["mean"], 4),
                "n": st["n"], "valid_s": st["valid_s"], "coverage": st["coverage"],
                "elapsed_s": round(active, 2), "required_valid_s": round(need_valid, 2),
                "reasons": fails, "rejections": st["rejections"],
                "intervals": [[round(e.start, 3), _r(e.end, 3)] for e in evs],
                "events": [e.index for e in evs],
                "attempts": 1 + max(e.attempt for e in evs),
            }

    def weak_channels(self, reference: str, channels: list[str]) -> list[dict]:
        out = []
        for ch in channels:
            feats = [{"id": f, "label": FEATURES[f].label, **{k: self.entries[reference].get(f, {}).get(k) for k in
                      ("status", "reasons", "valid_s", "coverage", "required_valid_s", "rejections")}}
                     for f in KEY_FEATURES[ch]]
            if any(f["status"] != "ok" for f in feats):
                out.append({"channel": ch, "label": CHANNEL_LABELS[ch], "features": feats})
        return out


def compare(spec, st: dict, base: dict | None) -> dict:
    """Signed change in original units against one baseline entry, with an explicit reason when unavailable."""
    if st["value"] is None:
        return {"baseline": base.get("value") if base else None, "change": None, "z": None, "reason": st["reason"]}
    if not base or base.get("value") is None:
        why = (base or {}).get("reasons") or ["baseline_unavailable"]
        return {"baseline": None, "change": None, "z": None, "reason": why[0]}
    change = st["value"] - base["value"]
    z, z_reason = None, None
    scale = base.get("spread")
    if base.get("n", 0) < Z_MIN_SAMPLES or scale is None or scale < 10 ** (-spec.precision) or not math.isfinite(scale):
        z_reason = "scale_unstable"
    else:
        z = round((st["median"] - base["median"]) / scale, 2)
    return {"baseline": base["value"], "change": round(change, 4), "z": z, "z_reason": z_reason, "reason": None}


def measure_event(ev: Event, attributed: dict, baselines: BaselineManager, selected: dict, now=None) -> dict:
    out = {}
    active = ev.active_s(now)
    for spec in ENABLED:
        off = selected.get(spec.channel)
        if off:
            out[spec.id] = {"value": None, "median": None, "observed_mean": None, "state": "Unavailable", "reason": off,
                            "underlying": None, "coverage": 0.0, "valid_s": 0.0, "n": 0, "expected": 0, "window": None,
                            "quality": None, "rejections": {}, "baseline": None, "change": None, "z": None,
                            "change_reason": off, "drift": None,
                            "changes": {r: {"baseline": None, "change": None, "z": None, "reason": off} for r in REFERENCES}}
            continue
        st = _stats(spec, attributed.get((ev.index, spec.id), []), active)
        top = next(iter(st["rejections"]), None)
        reason = None
        if ev.status == "skipped" and st["n"] < MIN_EVENT_SAMPLES:
            reason = "skipped"
        elif st["attainable"] < MIN_EVENT_SAMPLES:
            reason = "event_shorter_than_window"
        elif st["n"] == 0:
            reason = top or "stale"
        elif st["coverage"] < MIN_EVENT_COVERAGE:
            reason = "insufficient_coverage"
        elif st["n"] < MIN_EVENT_SAMPLES:
            reason = "insufficient_samples"
        m = {"value": None if reason else _r(st["mean"], 4), "median": None if reason else _r(st["median"], 4),
             "observed_mean": _r(st["mean"], 4), "n": st["n"], "expected": st["expected"], "valid_s": st["valid_s"],
             "coverage": st["coverage"], "window": st["window"], "quality": st["quality"],
             "reason": reason, "underlying": top if reason and top != reason else None, "rejections": st["rejections"]}
        m["changes"] = {r: compare(spec, m, baselines.entries[r].get(spec.id)) for r in REFERENCES}
        primary = m["changes"][ev.step["comparison_baseline"]]
        m.update(baseline=primary["baseline"], change=primary["change"], z=primary["z"],
                 change_reason=primary["reason"])
        is_base = ev.step["type"] in ("quiet_baseline", "speaking_baseline")
        if is_base:                                   # a baseline block is the reference, not a comparison
            m.update(change=None, z=None, change_reason=None)
        m["drift"] = None
        if ev.step["type"] == "recovery" and m["changes"]["quiet_rest"]["change"] is not None:
            base = baselines.entries["quiet_rest"][spec.id]
            limit = max(spec.drift_limit or 0.0, 2.0 * (base.get("spread") or 0.0))
            m["drift"] = bool(limit > 0 and abs(m["changes"]["quiet_rest"]["change"]) > limit)
            m["drift_limit"] = _r(limit, 4)
        if m["value"] is None:
            m["state"] = "Unavailable"
        elif not is_base and (primary["change"] is None or m["drift"]):
            m["state"] = "Recalibrate"
        elif st["coverage"] < 0.8:
            m["state"] = "Limited"
        else:
            m["state"] = "Ready"
        out[spec.id] = m
    _head_angle_caution(ev, out)
    return out


# Face ratios move with head angle on their own: on real video, jaw drop changed by about 5 % and eye opening by
# up to 20 % of their value for every 10 degrees of pitch (docs/VALIDATION-RECORDED-DATA.md). When a prompt was
# answered at a different head angle than the baseline, the comparison is kept but marked.
POSE_CAUTION_DEG = 8.0
POSE_SENSITIVE = ("eye_opening", "mouth_opening", "brow_height", "mouth_width", "lip_height", "jaw_drop", "gaze_h", "gaze_v")


def _head_angle_caution(ev: Event, out: dict) -> None:
    if ev.step["type"] in ("quiet_baseline", "speaking_baseline"):
        return
    turned = {axis: round(out[axis]["change"], 1) for axis in ("head_yaw", "head_pitch")
              if out.get(axis, {}).get("change") is not None and abs(out[axis]["change"]) >= POSE_CAUTION_DEG}
    if not turned:
        return
    for fid in POSE_SENSITIVE:
        m = out.get(fid)
        if m and m.get("change") is not None:
            m["caution"] = "head_angle_changed"
            m["caution_detail"] = turned
            if m["state"] == "Ready":
                m["state"] = "Limited"


def _fmt(v: float, spec, signed=False) -> str:
    s = f"{abs(v):.{spec.precision}f}" if signed else f"{v:.{spec.precision}f}"
    return s


def narrative(ev_doc: dict) -> list[str]:
    """Plain sentences derived only from this event's numbers."""
    out = []
    ref = REFERENCE_LABELS[ev_doc["comparison_baseline"]]
    for fid, m in ev_doc["measurements"].items():
        spec = FEATURES[fid]
        if fid not in {f for fs in KEY_FEATURES.values() for f in fs}:
            continue
        if ev_doc["type"] in ("quiet_baseline", "speaking_baseline"):
            if m["value"] is not None:
                out.append(f"{spec.label} averaged {_fmt(m['value'], spec)} {spec.unit} "
                           f"({round(100 * m['coverage'])}% of the window usable).")
            elif m["reason"] not in ("not_selected", "not_consented"):
                more = f" ({explain(m['underlying']).rstrip('.')})" if m.get("underlying") else ""
                out.append(f"{spec.label} unavailable: {explain(m['reason'])}{more}")
            continue
        if m["change"] is not None:
            direction = "above" if m["change"] > 0 else "below"
            s = (f"{spec.label} matched {ref}" if round(m["change"], spec.precision) == 0
                 else f"{spec.label} averaged {_fmt(m['change'], spec, True)} {spec.unit} {direction} {ref}")
            s += f" during {ev_doc['name'].lower()}."
            rej = [(k, v) for k, v in m["rejections"].items() if v >= 0.05]
            if rej:
                s += f" {explain(rej[0][0]).rstrip('.')} — {round(100 * rej[0][1])}% of the window excluded."
            if m.get("drift"):
                s += " This is outside the drift limit; consider recalibrating before comparing later prompts."
            if m.get("caution") == "head_angle_changed":
                turn = ", ".join(f"{'yaw' if k == 'head_yaw' else 'pitch'} {v:+.0f}°" for k, v in m["caution_detail"].items())
                s += f" The head angle differed from the baseline ({turn}), which shifts this measurement on its own."
            out.append(s)
        elif m["reason"] not in ("not_selected", "not_consented"):
            why = m["reason"] or m["change_reason"]
            more = f" ({explain(m['underlying']).rstrip('.')})" if m.get("underlying") else ""
            out.append(f"{spec.label} unavailable during {ev_doc['name'].lower()}: {explain(why)}{more}")
    return out


LIMITATIONS = [
    "Measurements describe observable changes in this session only, relative to this person's own baseline.",
    "A change in pulse, gaze, voice or movement cannot show whether someone is lying, guilty, concealing something or knows a hidden fact.",
    "Speaking, movement, lighting and sensor contact change these readings on their own.",
    "Facial movement measures (brow, lips, jaw, iris position, head movement) are distances on a face model. They show that part of "
    "the face moved, not why, and ARGUS attaches no label to them. Talking, glasses, lighting and head turns move them too.",
    "Quality thresholds are engineering defaults and have not been validated against reference instruments.",
    "Not a medical device. Not for employment screening, legal or forensic decisions, or covert monitoring.",
]


_KEY_IDS = {f for fs in KEY_FEATURES.values() for f in fs}


def min_prompt_s(spec) -> float:
    """Shortest prompt that can hold enough estimates of this measurement to report it."""
    return round(MIN_WINDOW_OVERLAP * spec.window_s + MIN_EVENT_SAMPLES * HOP_S, 1)


def short_prompts(steps: list[dict], inputs: list[str] | None = None) -> list[dict]:
    """Prompts too short for some measurements, so a protocol author sees it before a session, not after."""
    out = []
    for st in steps:
        missing = [{"id": f.id, "label": f.label, "needs_s": min_prompt_s(f)} for f in FEATURES.values()
                   if f.enabled and (not inputs or f.channel in inputs) and f.id in _KEY_IDS and st["duration_s"] < min_prompt_s(f)]
        if missing:
            out.append({"step": st["name"], "duration_s": st["duration_s"], "measurements": missing})
    return out


def build_document(sess, events: list[Event], samples: list[Sample], baselines: BaselineManager, selected: dict,
                   devices: dict, state: str, now: float | None = None, extra: dict | None = None,
                   blinks: list | None = None) -> dict:
    attributed = attribute(samples, events, now)
    ev_docs, tasks = [], []
    for ev in events:
        st = ev.step
        d = {"index": ev.index, "step_id": st["id"], "type": st["type"], "name": _event_name(ev),
             "kind": ev.kind, "attempt": ev.attempt, "channels": ev.channels,
             "prompt": st["prompt"], "guide": st["guide"], "markers": st["markers"], "spoken": st["spoken"],
             "start_s": round(ev.start, 3), "end_s": _r(ev.end, 3),
             "duration_s": _r((ev.end if ev.end is not None else (now or ev.start)) - ev.start, 3),
             "scheduled_s": ev.duration_s, "active_s": round(ev.active_s(now), 3),
             "pauses": [[round(a, 3), _r(b, 3)] for a, b in ev.pauses], "status": ev.status,
             "comparison_baseline": st["comparison_baseline"],
             "measurements": measure_event(ev, attributed, baselines, selected, now), "speech": ev.speech}
        d["blinks"] = _event_blinks(ev, d, blinks or [], selected, now)
        d["narrative"] = narrative(d)
        ev_docs.append(d)
        if st["options"] and ev.kind == "step":
            answered = ev.answer is not None
            tasks.append({
                "event_index": ev.index, "step_id": st["id"], "name": st["name"], "type": st["type"],
                "outcome_kind": OUTCOME_KIND.get(st["type"], "response"),
                "prompt": st["prompt"], "options_displayed": st["options"],
                "answer": ev.answer, "correct_answer": st["correct"],
                "correct": (ev.answer == st["correct"]) if answered and st["correct"] is not None else None,
                "latency_s": ev.latency_s,
                "status": "answered" if answered else ("skipped" if ev.status == "skipped" else
                                                       "ended" if ev.status == "ended" else "no_response"),
                "generated": st.get("generated"),
            })
    series = {}
    reason_codes: list[str] = []
    for spec in ENABLED:
        rows = [s for s in samples if s.feature == spec.id]
        if not rows:
            continue
        def code(s):
            if s.value is not None or not s.reasons:
                return None
            if s.reasons[0] not in reason_codes:
                reason_codes.append(s.reasons[0])
            return reason_codes.index(s.reasons[0])
        series[spec.id] = {"t": [round(s.t, 3) for s in rows], "v": [_r(s.value, 4) for s in rows],
                           "q": [round(s.quality, 2) for s in rows], "r": [code(s) for s in rows]}
    doc = {
        "schema": "argus.session", "schema_version": SESSION_SCHEMA_VERSION, "app_version": __version__,
        "feature_set_version": FEATURE_SET_VERSION,
        "session": {"id": sess.id, "pseudonym": sess.pseudonym, "source_mode": sess.mode,
                    "simulated": sess.mode == "demo", "scenario": sess.scenario if sess.mode == "demo" else None,
                    "created_utc": sess.created_utc, "state": state,
                    "began_utc": getattr(sess, "began_utc", None), "ended_utc": getattr(sess, "ended_utc", None),
                    "case_reference": getattr(sess, "case_reference", None),
                    "template": {**sess.template_summary, "seed": sess.seed},
                    "label": "SIMULATED — generated signals, real answers" if sess.mode == "demo" else "Live capture"},
        "consent": sess.consent,
        "timebase": {"clock": "host monotonic", "origin": "protocol start", "unit": "seconds", "hop_s": HOP_S,
                     "wall_time_use": "identification only"},
        "devices": devices,
        "features": {f.id: {"label": f.label, "unit": f.unit, "channel": f.channel, "window_s": f.window_s, "hop_s": HOP_S,
                            "precision": f.precision, "algorithm": f.algorithm, "enabled": f.enabled,
                            "disabled_reason": f.disabled_reason} for f in FEATURES.values()},
        "channels": {ch: {"label": CHANNEL_LABELS[ch], "selected": selected.get(ch) is None, "reason": selected.get(ch)}
                     for ch in CHANNELS},
        "baselines": baselines.entries,
        "events": ev_docs,
        "task_results": tasks,
        "annotations": list(sess.annotations),
        "operator_voice": [list(m) for m in getattr(sess, "operator_voice", [])],
        "notices": list(sess.notices),
        "samples": series,
        "reason_codes": reason_codes,
        "reasons": {c: explain(c) for c in set(reason_codes) | _used_reasons(ev_docs, baselines)},
        "limitations": LIMITATIONS,
        "model": {"enabled": False, "status": "No combined or learned score is included in this build."},
    }
    doc["signal_summary"] = signal_summary(ev_docs, doc["channels"], baselines.entries)
    # which individually shown item had been seen before: kept apart from the measurements, like task answers
    doc["item_series"] = [{"event_index": ev.index, "series": g["series"], "position": g["position"], "item": g["item"],
                           "was_shown": g["was_shown"], "onset_s": round(ev.start, 3)}
                          for ev in events for g in [ev.step.get("generated") or {}] if g.get("kind") == "series_item"]
    doc.update(extra or {})
    return doc


def signal_summary(ev_docs: list[dict], channels: dict, baselines: dict) -> dict:
    """Session-level answer to "did anything usable come out of this?", with what to do when it did not."""
    per = {}
    for ch, c in channels.items():
        if not c["selected"]:
            continue
        key = KEY_FEATURES[ch][0]
        compared = [e for e in ev_docs if e["type"] not in ("quiet_baseline", "speaking_baseline")]
        usable = sum(1 for e in compared if e["measurements"][key]["change"] is not None)
        why: dict[str, int] = {}
        for e in ev_docs:
            m = e["measurements"][key]
            if m["value"] is None or (e in compared and m["change"] is None):
                for code in (m.get("underlying"), m.get("reason"), m.get("change_reason")):
                    if code and code not in ("insufficient_coverage", "insufficient_samples"):
                        why[code] = why.get(code, 0) + 1
                        break
        base = baselines.get("quiet_rest", {}).get(key, {})
        for code in (base.get("rejections") or {}):
            why[code] = why.get(code, 0) + 2
            break
        top = sorted(why, key=lambda k: -why[k])[:2]
        per[ch] = {"label": c["label"], "prompts_compared": len(compared), "prompts_usable": usable,
                   "status": "ok" if compared and usable == len(compared) else "partial" if usable else "insufficient",
                   "reasons": top, "recovery": [r for r in (recover(t) for t in top) if r]}
    if not per:
        status = "insufficient"
    else:
        status = ("ok" if all(p["status"] == "ok" for p in per.values())
                  else "insufficient" if all(p["status"] == "insufficient" for p in per.values()) else "partial")
    headline = {"ok": "Every selected input produced usable comparisons.",
                "partial": "Some inputs or prompts did not produce a usable comparison.",
                "insufficient": "Insufficient signal: no selected input produced a usable comparison."}[status]
    return {"status": status, "headline": headline, "channels": per}


def _event_blinks(ev: Event, d: dict, blinks: list, selected: dict, now) -> dict:
    """Blink count per prompt from detected closures. Withheld when tracking missed part of the prompt."""
    if selected.get("camera"):
        return {"count": None, "per_min": None, "reason": selected["camera"]}
    eye = d["measurements"]["eye_opening"]
    if eye["coverage"] < 0.8:
        return {"count": None, "per_min": None, "reason": eye["reason"] or "insufficient_coverage",
                "underlying": next(iter(eye["rejections"]), None)}
    spans = ev.active(now)
    mine = [(t, ms) for t, ms in blinks if any(a <= t < b for a, b in spans)]
    active = ev.active_s(now)
    return {"count": len(mine), "per_min": round(60 * len(mine) / active, 1) if active >= 5 else None,
            "mean_duration_ms": round(mean(ms for _, ms in mine)) if mine else None, "reason": None,
            "note": None if active >= 5 else "Prompt too short for a per-minute rate."}


def _event_name(ev: Event) -> str:
    name = ev.step["name"]
    if ev.kind == "baseline_retry":
        return f"{name} (retry {ev.attempt}: {', '.join(ev.channels or [])})"
    if ev.kind == "baseline_extend":
        return f"{name} (extension: {', '.join(ev.channels or [])})"
    return name


def _used_reasons(ev_docs, baselines) -> set:
    used = set()
    for e in ev_docs:
        for m in e["measurements"].values():
            used.update(x for x in (m.get("reason"), m.get("underlying"), m.get("change_reason")) if x)
            used.update(m.get("rejections", {}))
            for c in m["changes"].values():
                used.update(x for x in (c.get("reason"), c.get("z_reason")) if x)
    for ref in baselines.entries.values():
        for b in ref.values():
            used.update(b.get("reasons") or [])
            used.update(b.get("rejections") or {})
    return used
