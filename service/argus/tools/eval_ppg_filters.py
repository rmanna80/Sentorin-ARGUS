"""Compare each candidate PPG filter, on its own, with the simple estimator.

    python -m argus.tools.eval_ppg_filters            (prints a Markdown table)

SYNTHETIC DATA ONLY. The motion artifact is a filtered mix of the acceleration axes plus an
uncorrelated part. These numbers say how the filters behave on that model, not on a finger.
"""
from __future__ import annotations
import sys
import time
import numpy as np
from ..conditioning import ppg
from ..conditioning.ppg_filters import KalmanRate, nlms_cancel, wavelet_denoise

FS = 100.0


def make(seconds=60.0, seed=0, motion=0.0, noise=12.0, step_at=None):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    bpm = 70 + 4 * np.sin(2 * np.pi * t / 40)
    if step_at is not None:
        bpm = np.where(t >= step_at, 82.0, 72.0)
    phase = 2 * np.pi * np.cumsum(bpm) / 60 / FS
    beats = t[1:][np.diff(np.floor(phase / (2 * np.pi) - 0.25)) > 0]          # times of sin(phase) maxima
    acc = rng.normal(0, 0.004, (3, t.size)) + np.array([[0.0], [0.0], [1.0]])
    artifact = np.zeros_like(t)
    if motion:
        burst = (np.sin(2 * np.pi * t / 15) > 0.2).astype(float)             # moving roughly 40% of the time
        m = np.stack([np.convolve(rng.normal(0, 1, t.size), np.ones(25) / 25, mode="same") for _ in range(3)]) * burst
        acc += 0.25 * m * 5
        artifact = motion * 600 * (0.8 * m[0] - 0.5 * m[1] + 0.3 * m[2]) * 5 + motion * 150 * rng.normal(0, 1, t.size) * burst
    ir = 50000 + 600 * np.sin(phase) + artifact + rng.normal(0, noise, t.size)
    return t, ir, acc, bpm, beats


def run(name, t, ir, acc, truth, beats, prefilter=None, gate=True, kalman=False):
    t0 = time.perf_counter()
    x = prefilter(ir, acc) if prefilter else ir
    cost = (time.perf_counter() - t0) / (t[-1] - t[0])
    kf, errs, n, ok = KalmanRate(), [], 0, 0
    for end in np.arange(6.0, t[-1], 0.5):
        i1 = int(end * FS)
        i0 = i1 - int(5.05 * FS)
        est = ppg.estimate_pulse(t[i0:i1], x[i0:i1], acc[0][i0:i1], acc[1][i0:i1], acc[2][i0:i1], motion_gate=gate)
        v = kf.update(est.bpm) if kalman else est.bpm
        n += 1
        if v is not None:
            ok += 1
            errs.append(abs(v - float(np.mean(truth[i0:i1]))))
    found = ppg.detect_beats(t, x, FS)
    timing = [abs(f - beats[np.argmin(np.abs(beats - f))]) for f in found] if len(found) else [np.nan]
    return {"name": name, "available": ok / n, "mae": float(np.mean(errs)) if errs else float("nan"),
            "p95": float(np.percentile(errs, 95)) if errs else float("nan"), "timing_ms": 1000 * float(np.median(timing)),
            "missed": max(0, len(beats) - len(found)) / len(beats), "extra": max(0, len(found) - len(beats)) / len(beats),
            "cost_ms_per_s": 1000 * cost}


def step_latency(kalman: bool) -> float:
    t, ir, acc, truth, _ = make(40, seed=5, step_at=20.0)
    kf = KalmanRate()
    for end in np.arange(6.0, 39.5, 0.5):
        i1 = int(end * FS)
        i0 = i1 - int(5.05 * FS)
        v = ppg.estimate_pulse(t[i0:i1], ir[i0:i1], acc[0][i0:i1], acc[1][i0:i1], acc[2][i0:i1]).bpm
        v = kf.update(v) if kalman else v
        if end > 20 and v is not None and v >= 72 + 0.9 * 10:
            return end - 20.0
    return float("nan")


METHODS = [
    ("Simple estimator (shipped)", dict()),
    ("Simple, motion gate off", dict(gate=False)),
    ("Accelerometer NLMS, gate off", dict(prefilter=lambda ir, acc: nlms_cancel(ir, *acc), gate=False)),
    ("Wavelet denoise, gate off", dict(prefilter=lambda ir, acc: wavelet_denoise(ir), gate=False)),
    ("Simple + Kalman rate smoothing", dict(kalman=True)),
]


def main() -> int:
    print("| Condition | Method | Available | Rate MAE (bpm) | Rate p95 (bpm) | Beat timing median (ms) | Missed beats | Extra beats | CPU ms per signal-s |")
    print("|---|---|---|---|---|---|---|---|---|")
    for cond, kw in [("Still hand", dict(motion=0.0)), ("Intermittent motion", dict(motion=1.0)), ("Strong motion", dict(motion=2.5))]:
        rows = []
        for seed in (1, 2, 3):
            t, ir, acc, truth, beats = make(60, seed=seed, **kw)
            rows.append([run(name, t, ir, acc, truth, beats, **m) for name, m in METHODS])
        for i, (name, _) in enumerate(METHODS):
            r = {k: float(np.nanmean([row[i][k] for row in rows])) for k in rows[0][i] if k != "name"}
            print(f"| {cond} | {name} | {r['available']:.0%} | {r['mae']:.2f} | {r['p95']:.2f} | {r['timing_ms']:.1f} | "
                  f"{r['missed']:.0%} | {r['extra']:.0%} | {r['cost_ms_per_s']:.2f} |")
    print()
    print(f"Step response (72 -> 82 bpm), time to reach 90% of the step: simple {step_latency(False):.1f} s, with Kalman smoothing {step_latency(True):.1f} s.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
