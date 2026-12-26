"""Monotonic session timebase, device-clock mapping and stream statistics."""
from __future__ import annotations
import math
import time
from collections import deque


class Clock:
    """Monotonic clock in seconds. Wall time is never used for ordering."""
    def now(self) -> float:
        return time.monotonic()


class ManualClock(Clock):
    """Deterministic clock for tests and fixture playback."""
    def __init__(self, start: float = 1000.0):
        self._t = float(start)

    def now(self) -> float:
        return self._t

    def advance(self, dt: float) -> float:
        self._t += dt
        return self._t


class ClockMapper:
    """Maps a device clock onto host monotonic time.

    target = min(arrival - device_t) over a sliding window: queueing only ever
    adds delay, so the minimum tracks the true offset. Once the window has
    filled, the applied offset moves towards that target at no more than
    `slew` seconds per second of device time, so the spacing between samples
    stays the device's own: on a busy computer the shortest delay changes from
    moment to moment, and following it in steps would put false gaps into the
    signal. A lasting change larger than `step_s` is applied at once (and is
    then visible downstream as a gap, which it is). Drift is the slope of the
    offset over time. A backwards or implausible device jump is a reset: the
    mapping re-anchors and the segment counter increments.
    """
    def __init__(self, window: int = 400, reset_back_s: float = 0.5, reset_fwd_s: float = 5.0,
                 slew: float = 0.002, step_s: float = 0.05):
        self.window = window
        self.slew = slew
        self.step_s = step_s
        self.reset_back_s = reset_back_s
        self.reset_fwd_s = reset_fwd_s
        self.segment = 0
        self.resets = 0
        self._clear()

    def _clear(self):
        self._diffs: deque[float] = deque(maxlen=self.window)
        self._last_dev: float | None = None
        self._anchor: tuple[float, float] | None = None   # (host, offset) at segment start
        self._drift_pts: deque[tuple[float, float]] = deque(maxlen=60)
        self.offset: float | None = None

    def map(self, device_t: float, arrival: float) -> tuple[float, bool]:
        """Returns (host_time_estimate, reset_happened)."""
        reset = False
        if self._last_dev is not None:
            step = device_t - self._last_dev
            if step < -self.reset_back_s or step > self.reset_fwd_s:
                self._clear()
                self.segment += 1
                self.resets += 1
                reset = True
        moved = 0.0 if self._last_dev is None or reset else max(0.0, device_t - self._last_dev)
        self._last_dev = device_t
        warm = len(self._diffs) < self.window
        self._diffs.append(arrival - device_t)
        target = min(self._diffs)
        if warm or self.offset is None or abs(target - self.offset) > self.step_s:
            self.offset = target
        else:
            room = self.slew * moved
            self.offset += max(-room, min(room, target - self.offset))
        if self._anchor is None:
            self._anchor = (arrival, self.offset)
        if len(self._diffs) == self.window and (not self._drift_pts or arrival - self._drift_pts[-1][0] >= 1.0):
            self._drift_pts.append((arrival, self.offset))
        return device_t + self.offset, reset

    @property
    def uncertainty_s(self) -> float | None:
        """Median excess delay over the minimum: how far a single sample may be mis-timed."""
        if len(self._diffs) < 5:
            return None
        d = sorted(x - self.offset for x in self._diffs)
        return d[len(d) // 2]

    @property
    def drift_ppm(self) -> float | None:
        p = self._drift_pts
        if len(p) < 10 or p[-1][0] - p[0][0] < 10:
            return None
        n = len(p)
        mx = sum(x for x, _ in p) / n
        my = sum(y for _, y in p) / n
        den = sum((x - mx) ** 2 for x, _ in p)
        return 1e6 * sum((x - mx) * (y - my) for x, y in p) / den if den else None


class StreamStats:
    """Measured rate, jitter, loss, staleness and reconnects for one input."""
    def __init__(self, nominal_hz: float | None = None):
        self.nominal_hz = nominal_hz
        self.count = 0
        self.dropped = 0          # lost in transit (sequence gaps) or dropped by a full buffer
        self.malformed = 0
        self.reconnects = 0
        self.last_arrival: float | None = None
        self.first_arrival: float | None = None
        self._intervals: deque[float] = deque(maxlen=500)
        self.max_queue = 0

    def arrived(self, t: float, n: int = 1):
        if self.first_arrival is None:
            self.first_arrival = t
        if self.last_arrival is not None and n == 1:
            self._intervals.append(t - self.last_arrival)
        self.last_arrival = t
        self.count += n

    def interval(self, dt: float):
        self._intervals.append(dt)

    def reset_window(self):
        self._intervals.clear()

    @property
    def rate_hz(self) -> float | None:
        if len(self._intervals) < 5:
            return None
        m = sum(self._intervals) / len(self._intervals)
        return 1.0 / m if m > 0 else None

    @property
    def jitter_ms(self) -> float | None:
        if len(self._intervals) < 5:
            return None
        m = sum(self._intervals) / len(self._intervals)
        return 1000 * math.sqrt(sum((x - m) ** 2 for x in self._intervals) / len(self._intervals))

    def stale_s(self, now: float) -> float | None:
        return None if self.last_arrival is None else max(0.0, now - self.last_arrival)

    def public(self, now: float) -> dict:
        r = lambda v, k=2: None if v is None else round(v, k)
        return {"nominal_hz": self.nominal_hz, "rate_hz": r(self.rate_hz), "jitter_ms": r(self.jitter_ms),
                "count": self.count, "dropped": self.dropped, "malformed": self.malformed,
                "reconnects": self.reconnects, "stale_s": r(self.stale_s(now)), "max_queue": self.max_queue}
