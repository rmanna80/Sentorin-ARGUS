"""Step 2 of the pulse validation. Run in the product environment.

Replays each converted recording through the same code a live session uses: samples are written as A2 serial frames,
parsed by the serial adapter, mapped onto the session clock, and estimated by PulseProcessor on the 0.5 s grid.
Each estimate is compared with the reference heart rate over the same 5 s window.
"""
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, save                                  # noqa: E402

from argus.adapters.serial_bridge import SerialBridgeAdapter   # noqa: E402
from argus.conditioning.ppg import PulseProcessor, estimate_pulse   # noqa: E402
from argus.serial_protocol import encode_v2                    # noqa: E402
from argus.timebase import ManualClock                         # noqa: E402

HOP, WINDOW, DELAY = 0.5, 5.0, 0.25


def reference_at(T, rec):
    """Reference heart rate for the window (T-5, T]."""
    if len(rec["beat_t"]):
        b = rec["beat_t"][(rec["beat_t"] > T - WINDOW) & (rec["beat_t"] <= T)]
        if len(b) < 4:
            return None
        rr = np.diff(b)
        if rr.max() > 1.8 * np.median(rr) or rr.min() < 0.55 * np.median(rr):     # a missed or extra reference beat
            return None
        return 60.0 / float(np.mean(rr))
    c = T - WINDOW / 2
    if c < rec["ref_t"][0] or c > rec["ref_t"][-1]:
        return None
    return float(np.interp(c, rec["ref_t"], rec["ref_bpm"]))


def replay(rec):
    """Yields (T, estimate dict) exactly as the engine would see them."""
    clock = ManualClock()
    adapter, proc = SerialBridgeAdapter(clock), PulseProcessor()
    adapter.state = "starting"          # what Adapter.start() sets; the port itself is replaced by the recording
    n, t0 = len(rec["ir"]), clock.now()
    next_T, out = HOP, []
    for i0 in range(0, n, 10):
        lines = "".join(encode_v2(i, i * 10000, int(rec["ir"][i]), *map(float, rec["acc"][i]), red=int(rec["red"][i])) + "\n"
                        for i in range(i0, min(i0 + 10, n)))
        clock.advance(0.1)
        adapter.ingest_bytes(lines.encode("ascii"), clock.now())
        proc.nominal_hz = adapter.stats.nominal_hz
        proc.feed(adapter.poll(clock.now()))
        while clock.now() - t0 - DELAY >= next_T:
            out.append((next_T, proc.compute(t0 + next_T + 0.0)))
            next_T += HOP
    return out, adapter


def score(pairs):
    """pairs: (estimate or None, reference or None, reasons)"""
    scored = [(e, r) for e, r, _ in pairs if r is not None]
    emitted = np.array([(e, r) for e, r in scored if e is not None], float).reshape(-1, 2)
    err = emitted[:, 0] - emitted[:, 1] if len(emitted) else np.array([])
    reasons = Counter(x for e, r, why in pairs if e is None for x in why)
    out = {"windows_with_reference": len(scored), "estimates_shown": int(len(emitted)),
           "coverage": round(len(emitted) / len(scored), 3) if scored else None,
           "withheld_reasons": dict(reasons.most_common())}
    if len(err):
        a = np.abs(err)
        out.update({"mae_bpm": round(float(a.mean()), 2), "bias_bpm": round(float(err.mean()), 2),
                    "rmse_bpm": round(float(np.sqrt((err ** 2).mean())), 2), "p95_abs_error_bpm": round(float(np.percentile(a, 95)), 2),
                    "max_abs_error_bpm": round(float(a.max()), 2), "within_3_bpm": round(float((a <= 3).mean()), 3),
                    "within_5_bpm": round(float((a <= 5).mean()), 3), "gross_errors_over_10_bpm": int((a > 10).sum())})
    return out


def run_one(path: Path, keep_series: bool):
    z = np.load(path, allow_pickle=False)
    rec = {k: z[k] for k in ("ir", "red", "acc", "ref_t", "ref_bpm", "beat_t")}
    meta = json.loads(str(z["meta"]))
    series, adapter = replay(rec)
    pairs, rows = [], []
    for T, est in series:
        bpm, sqi, why = est["pulse_rate"][:3]
        ref = reference_at(T, rec)
        pairs.append((bpm, ref, why))
        rows.append([round(T, 2), None if bpm is None else round(bpm, 2), None if ref is None else round(ref, 2), round(sqi, 3),
                     list(why), None if est["motion_rms"][0] is None else round(est["motion_rms"][0], 4)])
    res = {"recording": path.stem, **meta, "duration_s": round(len(rec["ir"]) / 100, 1), **score(pairs),
           "serial": {"malformed": adapter.decoder.malformed, "dropped": adapter.stats.dropped, "measured_hz": adapter.stats.public(0).get("rate_hz")}}
    # the same windows with the motion gate off: what the estimator alone would have shown
    ungated = []
    t = np.arange(len(rec["ir"])) / 100.0
    for T, est in series:
        i1 = int(round(T * 100)); i0 = max(0, i1 - 500)
        if i1 - i0 < 495 or i1 > len(t):
            continue
        e = estimate_pulse(t[i0:i1], rec["ir"][i0:i1].astype(float), *rec["acc"][i0:i1].T.astype(float), WINDOW, 100.0, motion_gate=False)
        ungated.append((e.bpm, reference_at(T, rec), e.reasons))
    res["motion_gate_off"] = score(ungated)
    # and with the octave check switched off: the estimator as it was before this validation
    import argus.conditioning.ppg as ppg
    before, tol = [], ppg.THRESHOLDS["octave_tolerance"]
    ppg.THRESHOLDS["octave_tolerance"] = -1.0
    try:
        for T, est in series:
            i1 = int(round(T * 100)); i0 = max(0, i1 - 500)
            if i1 - i0 < 495 or i1 > len(t):
                continue
            e = estimate_pulse(t[i0:i1], rec["ir"][i0:i1].astype(float), *rec["acc"][i0:i1].T.astype(float), WINDOW, 100.0)
            before.append((e.bpm, reference_at(T, rec), e.reasons))
    finally:
        ppg.THRESHOLDS["octave_tolerance"] = tol
    res["before_octave_check"] = score(before)
    if keep_series:
        res["series"] = rows
    return res


def pooled(results, pick):
    rows = [r for r in results if pick(r)]
    def w(key, sub=None):
        vals = [((r[sub] if sub else r).get(key), (r[sub] if sub else r).get("estimates_shown", 0)) for r in rows]
        vals = [(v, n) for v, n in vals if v is not None and n]
        return round(sum(v * n for v, n in vals) / sum(n for _, n in vals), 2) if vals else None
    tot = sum(r["windows_with_reference"] for r in rows); shown = sum(r["estimates_shown"] for r in rows)
    off = sum(r["motion_gate_off"]["estimates_shown"] for r in rows)
    return {"recordings": len(rows), "windows": tot, "shown": shown, "coverage": round(shown / tot, 3) if tot else None,
            "mae_bpm": w("mae_bpm"), "within_5_bpm": w("within_5_bpm"),
            "gross_errors_over_10_bpm": sum(r.get("gross_errors_over_10_bpm", 0) for r in rows),
            "before_octave_check": {"shown": sum(r["before_octave_check"]["estimates_shown"] for r in rows), "mae_bpm": w("mae_bpm", "before_octave_check"),
                                    "gross_errors_over_10_bpm": sum(r["before_octave_check"].get("gross_errors_over_10_bpm", 0) for r in rows)},
            "gate_off": {"shown": off, "mae_bpm": w("mae_bpm", "motion_gate_off"), "within_5_bpm": w("within_5_bpm", "motion_gate_off"),
                         "gross_errors_over_10_bpm": sum(r["motion_gate_off"].get("gross_errors_over_10_bpm", 0) for r in rows)}}


if __name__ == "__main__":
    files = sorted((WORK / "pulse").glob("*.npz"))
    if not files:
        raise SystemExit("run ref_pulse.py in the reference environment first")
    results = [run_one(p, keep_series=not p.stem.startswith("troika") or p.stem.startswith("troika_04_TYPE01")) for p in files]
    summary = {"resting_ecg_reference": pooled(results, lambda r: r["recording"].startswith("neurokit")),
               "max30102_raw_second_opinion": pooled(results, lambda r: r["recording"].startswith("max30102")),
               "other_ppg_second_opinion": pooled(results, lambda r: r["recording"].startswith(("heartpy", "mimic"))),
               "troika_running": pooled(results, lambda r: r["recording"].startswith("troika"))}
    save("pulse.json", {"summary": summary, "recordings": results})
    for r in results:
        g = r["motion_gate_off"]
        print(f"{r['recording']:26s} shown {r['estimates_shown']:4d}/{r['windows_with_reference']:4d}  MAE {r.get('mae_bpm', '-'):>6}  ≤5bpm {r.get('within_5_bpm', '-'):>5}"
              f"  gross {r.get('gross_errors_over_10_bpm', '-'):>3}  | gate off: shown {g['estimates_shown']:4d} MAE {g.get('mae_bpm', '-'):>6} gross {g.get('gross_errors_over_10_bpm', '-'):>4}"
              f"  | before octave check: MAE {r['before_octave_check'].get('mae_bpm', '-')} gross {r['before_octave_check'].get('gross_errors_over_10_bpm', '-')}")
    print(summary)
