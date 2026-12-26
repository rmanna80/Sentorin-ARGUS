"""Candidate PPG filters. NONE of these is in the live pipeline.

Each is compared on its own against the simple estimator (tools/eval_ppg_filters.py, results in
docs/PPG-FILTER-COMPARISON.md) before any combination is considered. A cleaner-looking trace is
not evidence: the comparison measures rate error, beat-timing error, availability and latency.
"""
from __future__ import annotations
import numpy as np


def nlms_cancel(ir, ax, ay, az, taps: int = 12, mu: float = 0.3, eps: float = 1e-6) -> np.ndarray:
    """Accelerometer-assisted adaptive noise cancellation (normalised LMS).
    The three acceleration axes are the noise reference; the error signal is the cleaned PPG."""
    d = np.asarray(ir, float)
    d = d - d.mean()
    ref = np.stack([np.asarray(a, float) - np.mean(a) for a in (ax, ay, az)])
    scale = np.std(d) or 1.0
    ref = ref / (np.std(ref, axis=1, keepdims=True) + eps)
    w = np.zeros((3, taps))
    out = np.zeros_like(d)
    for n in range(len(d)):
        x = ref[:, max(0, n - taps + 1):n + 1][:, ::-1]
        if x.shape[1] < taps:
            x = np.pad(x, ((0, 0), (0, taps - x.shape[1])))
        e = d[n] / scale - float(np.sum(w * x))
        w += mu * e * x / (eps + float(np.sum(x * x)))
        out[n] = e * scale
    return out + np.mean(ir)


def wavelet_denoise(ir, wavelet: str = "db4", level: int = 4) -> np.ndarray:
    """Soft-threshold wavelet denoising with the universal threshold; drops the slowest approximation."""
    import pywt
    x = np.asarray(ir, float)
    coeffs = pywt.wavedec(x - x.mean(), wavelet, level=level, mode="periodization")
    sigma = np.median(np.abs(coeffs[-1])) / 0.6745
    thr = sigma * np.sqrt(2 * np.log(len(x)))
    coeffs = [coeffs[0]] + [pywt.threshold(c, thr, mode="soft") for c in coeffs[1:]]
    return pywt.waverec(coeffs, wavelet, mode="periodization")[:len(x)] + x.mean()


class KalmanRate:
    """Scalar random-walk Kalman smoother for the pulse-rate sequence. Missing inputs widen the uncertainty."""
    def __init__(self, q: float = 0.15, r: float = 4.0):
        self.q, self.r = q, r
        self.x: float | None = None
        self.p = 25.0

    def update(self, bpm: float | None) -> float | None:
        if self.x is None:
            self.x = bpm
            return bpm
        self.p += self.q
        if bpm is None:
            return self.x
        k = self.p / (self.p + self.r)
        self.x += k * (bpm - self.x)
        self.p *= 1 - k
        return self.x
