"""Live camera and microphone inputs.

The window that shows the session owns the camera and microphone (one owner per device).
It sends JPEG frames and ~50 ms audio level blocks over the authenticated loopback socket;
these adapters timestamp, map the page clock onto the session clock, and queue the results.
"""
from __future__ import annotations
import queue
import threading
from ..conditioning.face import FaceObs, obs_from_result
from ..timebase import ClockMapper
from .base import Adapter


class CameraIngestAdapter(Adapter):
    channel = "camera"
    kind = "live"
    name = "webview-camera"

    def __init__(self):
        super().__init__()
        self.mapper = ClockMapper(window=60)
        self.stats.nominal_hz = 15.0

    def start(self, now: float):
        super().start(now)
        self.mapper = ClockMapper(window=60)

    last_T: float | None = None

    def health(self, now: float):
        return _clock_health(self, now)

    def push_result(self, result: dict, client_ms: float, arrival: float) -> bool:
        """Called by the face worker thread with one processed frame."""
        if self.closed or self.state not in ("starting", "ok"):
            return False
        T, _ = self.mapper.map(client_ms / 1000.0, arrival)
        self.last_T = T
        self.stats.arrived(arrival)
        return self._put(obs_from_result(T, result))

    def meta(self) -> dict:
        return {**super().meta(), "clock_uncertainty_ms": _ms(self.mapper.uncertainty_s),
                "clock_drift_ppm": self.mapper.drift_ppm, "segments": self.mapper.segment + 1}


class AudioIngestAdapter(Adapter):
    channel = "audio"
    kind = "live"
    name = "webview-microphone"

    def __init__(self):
        super().__init__()
        self.mapper = ClockMapper(window=100)
        self.stats.nominal_hz = 20.0

    def start(self, now: float):
        super().start(now)
        self.mapper = ClockMapper(window=100)

    last_T: float | None = None

    def health(self, now: float):
        return _clock_health(self, now)

    def push_blocks(self, blocks: list[dict], arrival: float) -> bool:
        """blocks: {'t': page ms at block end, 'd': duration ms, 'rms', 'peak', 'clip', 'band'?, 'pitch'?}"""
        if self.closed or self.state not in ("starting", "ok"):
            return False
        for b in blocks:
            T, _ = self.mapper.map(float(b["t"]) / 1000.0, arrival)
            self.last_T = T
            self.stats.interval(float(b["d"]) / 1000.0)
            self._put((T, float(b["d"]) / 1000.0, float(b["rms"]), float(b["peak"]), float(b.get("clip", 0.0)),
                       None if b.get("band") is None else float(b["band"]),
                       None if b.get("pitch") is None else max(0.0, min(1.0, float(b["pitch"])))))
        self.stats.arrived(arrival, len(blocks))
        return True

    def meta(self) -> dict:
        return {**super().meta(), "clock_uncertainty_ms": _ms(self.mapper.uncertainty_s),
                "clock_drift_ppm": self.mapper.drift_ppm}


def _ms(v):
    return None if v is None else round(1000 * v, 2)


def _clock_health(adapter, now: float):
    """Adds delivery timing to a live adapter's health: how late data arrives and how well its clock is mapped."""
    h = Adapter.health(adapter, now)
    h.stats["clock_uncertainty_ms"] = _ms(adapter.mapper.uncertainty_s)
    h.stats["newest_data_age_ms"] = _ms(None if adapter.last_T is None else now - adapter.last_T)
    return h


class FaceWorker:
    """One thread that owns the face model. Keeps at most one queued frame: when processing
    falls behind, the stale frame is dropped rather than letting capture back up."""

    def __init__(self, clock):
        self.clock = clock
        self._q: queue.Queue = queue.Queue(maxsize=1)
        self._thread: threading.Thread | None = None
        self._engine = None
        self.error: str | None = None
        self.dropped = 0
        self.latency_ms: list[float] = []
        self._stop = threading.Event()
        self.overlay: dict | None = None      # newest frame's contours for the operator's preview; display only
        self.overlay_seq = 0

    def available(self) -> bool:
        try:
            import mediapipe  # noqa: F401
            import cv2  # noqa: F401
            return self.error is None
        except Exception as exc:  # pragma: no cover - depends on install
            self.error = f"{type(exc).__name__}: {str(exc)[:160]}"
            return False

    def submit(self, adapter: CameraIngestAdapter, jpeg: bytes, client_ms: float) -> bool:
        if adapter.closed or adapter.state not in ("starting", "ok"):
            return False
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="argus-face", daemon=True)
            self._thread.start()
        item = (adapter, jpeg, client_ms, self.clock.now())
        try:
            self._q.put_nowait(item)
        except queue.Full:
            try:
                self._q.get_nowait()
                self.dropped += 1
                adapter.stats.dropped += 1
            except queue.Empty:
                pass
            try:
                self._q.put_nowait(item)
            except queue.Full:
                self.dropped += 1
        return True

    def _run(self):
        try:
            from ..conditioning.face import FaceMeshEngine
            self._engine = FaceMeshEngine()
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            return
        while not self._stop.is_set():
            try:
                adapter, jpeg, client_ms, arrival = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                result = self._engine.process_jpeg(jpeg)
            except Exception as exc:
                self.error = f"{type(exc).__name__}"
                continue
            del jpeg                                    # the frame is never stored
            shapes = result.pop("overlay", [])
            if adapter.push_result(result, client_ms, arrival):
                self.overlay_seq += 1
                self.overlay = {"seq": self.overlay_seq, "t": client_ms, "faces": shapes, "count": result.get("count", 0),
                                "gate": result.get("gate"), "eye": result.get("eye"), "mouth": result.get("mouth"),
                                "yaw": result.get("yaw"), "pitch": result.get("pitch"), "brightness": result.get("brightness"),
                                "background": result.get("background_faces", 0),
                                **{k: result.get(k) for k in ("brow", "mouth_w", "lip_h", "jaw", "gaze_h", "gaze_v")}}
            self.latency_ms = (self.latency_ms + [1000 * (self.clock.now() - arrival)])[-200:]

    def flush(self):
        """Drops any queued frame and the preview overlay. Called on withdrawal before the adapters are closed."""
        self.overlay = None
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def shutdown(self):
        self._stop.set()
        self.flush()
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None
        if self._engine:
            self._engine.close()
            self._engine = None
