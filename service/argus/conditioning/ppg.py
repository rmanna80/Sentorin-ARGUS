"""Pulse conditioning: sample validity, signal quality and the simple pulse estimator.

The estimator is v0.1's autocorrelation method ported to Python and generalised to the
measured sample rate, with parabolic peak interpolation. Thresholds are engineering
defaults carried over from v0.1; none has been validated on a physical sensor.
PRV helpers at the bottom are exercised by fixtures only and are not surfaced as
measurements (see features.py: prv_* disabled, reason "not_validated").
"""
from __future__ import annotations
from dataclasses import dataclass, field
import numpy as np

IR_MAX = 262143
THRESHOLDS = {
    "min_dc": 100.0,            # counts; below this there is no finger on the sensor
    "min_sample": 2.0,          # counts; a zero sample is a dropout
    "max_motion_g": 0.08,       # accelerometer RMS about the window mean
    "min_ac_ratio": 0.0005,     # detrended RMS / DC
    "min_periodicity": 0.6,     # normalised autocorrelation at the chosen lag
    "max_dt_dev": 0.3,          # allowed |dt - nominal| as a fraction of nominal
    "bpm_range": (40.0, 176.0),
    "min_fill": 0.99,           # fraction of the window that must hold samples
    "octave_tolerance": 0.10,   # a peak within this fraction of lag/2 or lag/3 counts as the same rhythm one octave up
    "octave_min_ratio": 0.5,    # ...when it is at least this tall relative to the chosen peak
    "max_envelope_ratio": 5.0,  # largest / smallest pulsatile RMS across the 1 s pieces of the window
}


@dataclass
class PulseEstimate:
    bpm: float | None
    sqi: float                              # 0..1; periodicity when every gate passes, else 0
    reasons: tuple[str, ...]
    motion_g: float | None = None
    periodicity: float | None = None
    components: dict = field(default_factory=dict)   # gate name -> bool, for the explanation drawer


def motion_rms(ax, ay, az) -> float:
    return float(np.sqrt(np.var(ax) + np.var(ay) + np.var(az)))


def estimate_pulse(t, ir, ax, ay, az, window_s: float = 5.0, nominal_hz: float | None = None, motion_gate: bool = True) -> PulseEstimate:
    """t in seconds (monotonic, one segment). Uses the last `window_s` of data."""
    th = THRESHOLDS
    t = np.asarray(t, float)
    comp: dict = {}
    if t.size < 8:
        return PulseEstimate(None, 0.0, ("collecting",), components=comp)
    keep = t >= t[-1] - window_s
    t, ir = t[keep], np.asarray(ir, float)[keep]
    ax, ay, az = (np.asarray(a, float)[keep] for a in (ax, ay, az))
    dt = np.diff(t)
    med = float(np.median(dt))
    if med <= 0:
        return PulseEstimate(None, 0.0, ("timing_gap",), components=comp)
    fs = 1.0 / med
    span = t[-1] - t[0] + med
    comp["window_filled"] = bool(span >= window_s * th["min_fill"])
    if not comp["window_filled"]:
        return PulseEstimate(None, 0.0, ("collecting",), components=comp)
    comp["timing"] = bool(np.all(np.abs(dt - med) <= th["max_dt_dev"] * med)
                          and (nominal_hz is None or abs(fs - nominal_hz) <= 0.05 * nominal_hz))
    if not comp["timing"]:
        return PulseEstimate(None, 0.0, ("timing_gap",), components=comp)
    dc = float(ir.mean())
    comp["clipping"] = bool(ir.max() < IR_MAX)
    comp["contact"] = bool(dc >= th["min_dc"] and ir.min() >= th["min_sample"])
    if not comp["clipping"]:
        return PulseEstimate(None, 0.0, ("clipping",), components=comp)
    if not comp["contact"]:
        return PulseEstimate(None, 0.0, ("poor_contact",), components=comp)
    motion = motion_rms(ax, ay, az)
    comp["motion"] = bool(motion <= th["max_motion_g"])
    if not comp["motion"] and motion_gate:               # motion_gate=False is for filter evaluation only
        return PulseEstimate(None, 0.0, ("motion",), motion, components=comp)
    half = max(1, int(round(fs * 0.5)))
    kernel = np.ones(2 * half + 1) / (2 * half + 1)
    y = (ir - np.convolve(ir, kernel, mode="same"))[half:-half]       # 1 s moving-mean detrend, edges trimmed
    rms = float(np.sqrt(np.mean(y * y)))
    comp["amplitude"] = bool(rms / dc >= th["min_ac_ratio"])
    if float(np.ptp(ir)) < 1.0:                                        # counts are integers: no variation at all
        return PulseEstimate(None, 0.0, ("flatline",), motion, components=comp)
    if not comp["amplitude"]:
        return PulseEstimate(None, 0.0, ("weak_signal",), motion, components=comp)
    # A finger that shifts on the sensor changes the size of the signal several-fold within a second, often with no
    # hand acceleration to trip the motion gate. On clean real recordings the 1 s pieces of a window differ by at
    # most 3.6x; in a disturbed stretch of one they differed by 7x to 100x (docs/VALIDATION-RECORDED-DATA.md).
    step = int(round(fs))
    pieces = [float(np.sqrt(np.mean(y[i:i + step] ** 2))) for i in range(0, y.size - step + 1, step)]
    comp["stability"] = bool(len(pieces) < 2 or max(pieces) <= th["max_envelope_ratio"] * max(min(pieces), 1e-9))
    if not comp["stability"]:
        return PulseEstimate(None, 0.0, ("unstable_signal",), motion, components=comp)
    lo = int(np.floor(fs * 60.0 / th["bpm_range"][1]))
    hi = min(int(np.ceil(fs * 60.0 / th["bpm_range"][0])), y.size // 2)
    ac = np.full(hi + 2, -1.0)
    for lag in range(max(1, lo - 1), hi + 2):
        a, b = y[lag:], y[:-lag]
        den = float(np.sqrt(np.dot(a, a) * np.dot(b, b)))
        ac[lag] = float(np.dot(a, b)) / den if den else -1.0
    idx = np.arange(lo, hi + 1)
    is_peak = (ac[idx] > ac[idx - 1]) & (ac[idx] >= ac[idx + 1])
    comp["periodicity"] = False
    if not is_peak.any():
        return PulseEstimate(None, 0.0, ("irregular",), motion, components=comp)
    best = ac[idx][is_peak].max()
    good = idx[is_peak & (ac[idx] > th["min_periodicity"]) & (ac[idx] >= 0.9 * best)]
    if good.size == 0:
        return PulseEstimate(None, 0.0, ("irregular",), motion, float(best), components=comp)
    lag = int(good[0])                                              # first qualifying peak = fundamental
    # Octave check. A 5 s window can match itself better two beats later than one beat later (alternating beat size,
    # a breath, an early beat), which pushes the one-beat peak under "90 % of the best" and halves the reported rate.
    # Found on a real resting recording (docs/VALIDATION-RECORDED-DATA.md). If a peak that clears the periodicity
    # threshold on its own sits at a half or a third of the chosen lag, that shorter lag is the beat. If such a peak
    # is clearly there but too weak to qualify, the octave is ambiguous and no rate is shown.
    peaks = idx[is_peak]
    moved = True
    while moved:
        moved = False
        for k in (2, 3):
            near = peaks[(np.abs(peaks * k - lag) <= th["octave_tolerance"] * lag) & (ac[peaks] >= th["octave_min_ratio"] * ac[lag])]
            if near.size:
                shorter = int(near[np.argmax(ac[near])])
                if ac[shorter] <= th["min_periodicity"]:
                    return PulseEstimate(None, 0.0, ("irregular",), motion, float(ac[lag]), components=comp)
                lag, moved = shorter, True
                break
    y0, y1, y2 = ac[lag - 1], ac[lag], ac[lag + 1]
    den = y0 - 2 * y1 + y2
    frac = 0.5 * (y0 - y2) / den if den else 0.0
    comp["periodicity"] = True
    per = float(y1)
    return PulseEstimate(60.0 * fs / (lag + frac), max(0.0, min(1.0, per)), (), motion, per, comp)


class PulseProcessor:
    """Holds a bounded window of bridge samples and answers 'what was the pulse at time T'."""
    channel = "pulse"

    def __init__(self, window_s: float = 5.0, keep_s: float = 12.0):
        self.window_s = window_s
        self.keep_s = keep_s
        self.nominal_hz: float | None = None
        self._rows: list[tuple] = []        # (T, ir, ax, ay, az, seg)
        self.last_estimate: PulseEstimate | None = None

    def feed(self, rows: list[tuple]):
        self._rows.extend(rows)
        if self._rows:
            cut = self._rows[-1][0] - self.keep_s
            if self._rows[0][0] < cut:
                self._rows = [r for r in self._rows if r[0] >= cut]

    def clear(self):
        self._rows = []

    def compute(self, T: float) -> dict:
        """Returns feature_id -> (value, quality, reasons, t0, t1)."""
        w = self.window_s
        rows = [r for r in self._rows if T - w - 0.05 <= r[0] <= T]
        out = {}
        recent = [r for r in rows if r[0] >= T - 1.0]
        if not rows or rows[-1][0] < T - 0.5:
            reason = ("stale",) if self._rows else ("no_device",)
            return {"pulse_rate": (None, 0.0, reason, T - w, T), "motion_rms": (None, 0.0, reason, T - 1.0, T)}
        if len({r[5] for r in rows}) > 1:
            rows = [r for r in rows if r[5] == rows[-1][5]]
            est = PulseEstimate(None, 0.0, ("timebase_reset",))
        else:
            a = np.array([r[:5] for r in rows], float)
            est = estimate_pulse(a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], w, self.nominal_hz)
        out["pulse_rate"] = (est.bpm, est.sqi, est.reasons, T - w, T)
        if len(recent) >= 10:
            m = np.array([r[2:5] for r in recent], float)
            out["motion_rms"] = (motion_rms(m[:, 0], m[:, 1], m[:, 2]), 1.0, (), T - 1.0, T)
        else:
            out["motion_rms"] = (None, 0.0, ("stale",), T - 1.0, T)
        self.last_estimate = est
        return out


# --------------------------------------------------------------------------------------
# PRV helpers. Fixture-tested only. Not exposed as measurements until beat timing has been
# compared with a reference on real hardware (docs/ALGORITHMS.md, "Gated measurements").
# --------------------------------------------------------------------------------------
def bandpass(x, fs: float, lo: float = 0.7, hi: float = 3.5, order: int = 2):
    from scipy.signal import butter, sosfiltfilt
    sos = butter(order, [lo, hi], btype="band", fs=fs, output="sos")
    return sosfiltfilt(sos, np.asarray(x, float))


def detect_beats(t, ir, fs: float) -> np.ndarray:
    """Systolic peak times (s) with sub-sample parabolic refinement. Zero-phase filter: no latency shift."""
    from scipy.signal import find_peaks
    t = np.asarray(t, float)
    y = bandpass(ir, fs)
    peaks, _ = find_peaks(y, distance=max(1, int(fs * 0.33)), prominence=0.5 * float(np.std(y)))
    out = []
    for p in peaks:
        if 0 < p < y.size - 1:
            den = y[p - 1] - 2 * y[p] + y[p + 1]
            frac = 0.5 * (y[p - 1] - y[p + 1]) / den if den else 0.0
            out.append(t[p] + frac / fs)
    return np.array(out)


def correct_ibis(ibi_ms, tolerance: float = 0.2, kernel: int = 5) -> tuple[np.ndarray, int]:
    """Drops intervals deviating more than `tolerance` from the local median. Returns (kept, n_removed)."""
    ibi = np.asarray(ibi_ms, float)
    if ibi.size < 3:
        return ibi, 0
    pad = kernel // 2
    padded = np.pad(ibi, pad, mode="edge")
    local = np.array([np.median(padded[i:i + kernel]) for i in range(ibi.size)])
    ok = (np.abs(ibi - local) <= tolerance * local) & (ibi > 300) & (ibi < 1700)
    return ibi[ok], int((~ok).sum())


def prv_metrics(ibi_ms) -> dict:
    ibi = np.asarray(ibi_ms, float)
    if ibi.size < 3:
        return {"sdnn": None, "rmssd": None, "pnn50": None, "n": int(ibi.size)}
    d = np.diff(ibi)
    return {"sdnn": float(np.std(ibi, ddof=1)), "rmssd": float(np.sqrt(np.mean(d * d))),
            "pnn50": float(100.0 * np.mean(np.abs(d) > 50.0)), "n": int(ibi.size)}
