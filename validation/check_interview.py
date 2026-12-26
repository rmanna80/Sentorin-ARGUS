"""Reads the simulated interview's session document and compares it with what was actually played into the app."""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, save                                   # noqa: E402

run = Path(sys.argv[1] if len(sys.argv) > 1 else WORK / "interview" / "run")
doc = json.loads((run / "session.json").read_text())
timing = json.loads((run / "timing.json").read_text())
sched = json.loads((WORK / "interview" / "microphone.schedule.json").read_text())
rec = np.load(WORK / "pulse" / "neurokit_resting_5min.npz", allow_pickle=False)
beats = rec["beat_t"] + timing["bridge"]["first_sample_epoch"]          # ECG beat times on the wall clock
t0 = timing["begin_epoch"]
pause = (timing.get("pause_epoch"), timing.get("resume_epoch"))
paused_s = (pause[1] - pause[0]) if pause[0] else 0.0


def wall(session_s: float) -> float:
    """Session seconds -> wall clock. The session clock keeps running through a pause (the prompt is extended)."""
    return t0 + session_s


def ecg_rate(a: float, b: float):
    x = beats[(beats >= wall(a)) & (beats <= wall(b))]
    return None if len(x) < 4 else 60.0 / float(np.mean(np.diff(x)))


def played(kind: str, a: float, b: float) -> float:
    """Seconds of `kind` in the microphone track during session interval [a, b]."""
    out = 0.0
    for it in sched["items"]:
        if it["kind"] != kind:
            continue
        s0, s1 = timing["mic_open_epoch"] + it["start_s"], timing["mic_open_epoch"] + it["end_s"]
        lo, hi = max(wall(a), s0), min(wall(b), s1)
        if hi > lo:
            out += (hi - lo) - (max(0.0, min(hi, pause[1]) - max(lo, pause[0])) if pause[0] else 0.0)   # nothing is captured while paused
    return out


rows, issues = [], []
print(f"{'event':22s} {'t':>6s} {'dur':>5s} | {'pulse':>6s} {'ECG':>6s} {'err':>5s} {'cov':>4s} | {'eye':>6s} {'cov':>4s} {'state':9s} {'yawΔ':>5s} | {'speech s':>8s} {'played':>6s} {'typing':>6s} {'onset':>5s} {'pauses':>6s} | blinks answer")
for ev in doc["events"]:
    m, a, d = ev["measurements"], ev["start_s"], ev.get("duration_s") or 0
    b = a + d
    ref = ecg_rate(max(a - 4.5, 0), b)
    p, eye = m["pulse_rate"], m["eye_opening"]
    sp = ev.get("speech") or {}
    row = {"event": ev["name"], "type": ev["type"], "start_s": a, "duration_s": d, "pulse_bpm": p["value"], "ecg_bpm": None if ref is None else round(ref, 1),
           "pulse_coverage": p["coverage"], "eye_opening": eye["value"], "eye_coverage": eye["coverage"], "eye_state": eye["state"], "eye_reason": eye.get("reason") or eye.get("caution"),
           "head_yaw_change": m["head_yaw"]["change"], "speech_time_s": sp.get("speech_time_s"), "speech_played_s": round(played("speech", a, b), 1),
           "typing_played_s": round(played("typing", a, b), 1), "operator_played_s": round(played("operator", a, b), 1), "operator_marked_s": sp.get("operator_voice_s"),
           "after_operator_s": sp.get("latency_after_operator_s"), "voice_at_prompt_start": sp.get("voice_at_prompt_start"), "voice_onset_s": sp.get("voice_onset_latency_s"), "pauses": sp.get("pause_count"),
           "blinks": (ev.get("blinks") or {}).get("count"), "answer": ev.get("answer"), "status": ev["status"]}
    rows.append(row)
    f = lambda v, n=1: "—" if v is None else f"{v:.{n}f}"
    err = None if (p["value"] is None or ref is None) else p["value"] - ref
    print(f"{ev['name'][:22]:22s} {a:6.1f} {d:5.1f} | {f(p['value']):>6s} {f(ref):>6s} {f(err):>5s} {f(p['coverage'], 2):>4s} | {f(eye['value'], 3):>6s} {f(eye['coverage'], 2):>4s} {eye['state'][:9]:9s} {f(m['head_yaw']['change'], 0):>5s} | "
          f"{f(sp.get('speech_time_s')):>8s} {row['speech_played_s']:>6.1f} {row['typing_played_s']:>6.1f} {f(sp.get('voice_onset_latency_s')):>5s} {str(sp.get('pause_count')):>6s} | {row['blinks']} | op {row['operator_played_s']}/{row['operator_marked_s']} after {row['after_operator_s']} carried {row['voice_at_prompt_start']}")
    if err is not None and abs(err) > 5:
        issues.append(f"{ev['name']}: pulse {p['value']:.1f} vs ECG {ref:.1f}")
    if row["typing_played_s"] > 3 and row["speech_played_s"] < 0.5 and (sp.get("speech_time_s") or 0) > 1.0:
        issues.append(f"{ev['name']}: {sp['speech_time_s']} s counted as voice while only typing was played")
    if row["operator_played_s"] > 1 and (sp.get("operator_voice_s") or 0) < 0.8 * row["operator_played_s"]:
        issues.append(f"{ev['name']}: the operator spoke for {row['operator_played_s']} s but only {sp.get('operator_voice_s')} s was marked")
    if (sp.get("speech_time_s") or 0) > row["speech_played_s"] + 1.5:
        issues.append(f"{ev['name']}: {sp.get('speech_time_s')} s counted as the participant's voice, {row['speech_played_s']} s was played")
    if row["speech_played_s"] > 5 and (sp.get("speech_time_s") or 0) < 0.6 * row["speech_played_s"]:
        issues.append(f"{ev['name']}: {sp.get('speech_time_s')} s of voice found, {row['speech_played_s']} s of speech played")
errs = [r["pulse_bpm"] - r["ecg_bpm"] for r in rows if r["pulse_bpm"] is not None and r["ecg_bpm"] is not None]
summary = {"events": len(rows), "pulse_events_compared": len(errs), "pulse_mean_abs_error_bpm": round(float(np.mean(np.abs(errs))), 2) if errs else None,
           "pulse_max_abs_error_bpm": round(float(np.max(np.abs(errs))), 2) if errs else None,
           "annotations": doc.get("annotations"), "pauses": doc.get("pauses") or doc["session"].get("pauses"), "signal_summary": doc["signal_summary"]["status"],
           "saved_to_history": timing.get("saved_to_history"), "camera": {k: doc["devices"]["camera"]["stats"].get(k) for k in ("rate_hz", "jitter_ms", "count", "dropped")}, "load": timing.get("load"), "issues": issues}
print(json.dumps({k: v for k, v in summary.items() if k != 'load'}, indent=1)[:1800])
for row in summary['load'] or []:
    print('  load', row)
print("notices:", [n["message"][:110] for n in doc.get("notices", [])][:12])
save("interview.json", {"summary": summary, "events": rows})
