"""Pulse/motion bridge over a serial port (v0.1 lines and the A2 protocol).

The service owns the port; nothing else opens it. A read error or unplug marks the
channel lost and closes the port. It is never reopened automatically: the operator
retries the channel explicitly.
"""
from __future__ import annotations
import threading
from ..serial_protocol import LineDecoder, SequenceTracker, FLAG_PPG_OVERFLOW
from ..timebase import ClockMapper
from .base import Adapter

BAUD = 115200


class SerialBridgeAdapter(Adapter):
    channel = "pulse"
    kind = "live"
    name = "serial-bridge"

    def __init__(self, clock, opener=None):
        super().__init__()
        self.clock = clock
        self._opener = opener or _open_pyserial
        self._port = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.decoder = LineDecoder()
        self.tracker = SequenceTracker()
        self.mapper = ClockMapper()
        self.stats.nominal_hz = 100.0
        self.overflows = 0

    def discover(self) -> list[dict]:
        try:
            from serial.tools import list_ports
            return [{"port": p.device, "description": p.description or "", "hwid": p.hwid or ""}
                    for p in list_ports.comports()]
        except Exception:
            return []

    def start(self, now: float):
        port = self.config.get("port")
        if not port:
            self.state, self.reason, self.detail = "error", "no_device", "No serial port selected"
            return
        self._close_port()
        super().start(now)
        self.decoder, self.tracker, self.mapper = LineDecoder(), SequenceTracker(), ClockMapper()
        try:
            self._port = self._opener(port)
        except Exception as exc:
            self._port = None
            denied = "ermission" in str(exc) or "ccess" in str(exc)
            self.state = "error"
            self.reason = "permission_denied" if denied else "no_device"
            self.detail = f"Could not open {port}" + (" (in use or access denied)" if denied else "")
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._port, self._stop), name="argus-serial", daemon=True)
        self._thread.start()

    def _run(self, port, stop: threading.Event):
        try:
            while not stop.is_set():
                data = port.read(256)
                if stop.is_set():
                    break
                if data:
                    self.ingest_bytes(data, self.clock.now())
        except Exception:
            if not stop.is_set():
                self.mark_lost("channel_interrupted", "Serial port disconnected")
        finally:
            try:
                port.close()
            except Exception:
                pass

    def ingest_bytes(self, data: bytes, arrival: float):
        """Parses bytes and queues rows (T, ir, ax, ay, az, segment). Public so fixtures can drive it."""
        samples = self.decoder.feed(data)
        self.stats.malformed = self.decoder.malformed
        prev_T = None
        for s in samples:
            dev_t = self.tracker.update(s)
            T, reset = self.mapper.map(dev_t, arrival)
            if reset:
                self.tracker.reset()
                self.tracker.update(s)
                self.stats.reset_window()
                prev_T = None
            self.saw_red = self.saw_red or s.red is not None
            if s.flags & FLAG_PPG_OVERFLOW:
                self.overflows += 1
            if prev_T is not None:
                self.stats.interval(T - prev_T)
            elif self._last_T is not None and not reset:
                self.stats.interval(T - self._last_T)
            prev_T = self._last_T = T
            self._put((T, s.ir, s.ax, s.ay, s.az, self.mapper.segment))
        if samples:
            self.stats.arrived(arrival, len(samples))
        self.info = dict(self.decoder.info)

    _last_T: float | None = None
    saw_red = False
    info: dict = {}

    def _close_port(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.5)
        self._thread = None
        if self._port is not None:
            try:
                self._port.close()
            except Exception:
                pass
            self._port = None
        self._last_T = None

    def stop(self):
        self._close_port()
        super().stop()

    def health(self, now: float):
        h = super().health(now)
        h.stats.update({"lost_samples": self.tracker.lost, "device_resets": self.mapper.resets,
                        "fifo_overflows": self.overflows})
        return h

    def meta(self) -> dict:
        proto = sorted(self.decoder.proto_seen)
        return {**super().meta(), "baud": BAUD, "protocols_seen": ["v0.1" if p == 1 else "A2" for p in proto],
                "bridge_info": self.info, "segments": self.mapper.segment + 1, "device_resets": self.mapper.resets,
                "lost_samples": self.tracker.lost,
                "clock_uncertainty_ms": None if self.mapper.uncertainty_s is None else round(1000 * self.mapper.uncertainty_s, 2),
                "clock_drift_ppm": self.mapper.drift_ppm,
                "has_red": self.saw_red, "note_v01": "v0.1 lines carry IR and acceleration only"}


def _open_pyserial(port: str):
    import serial
    return serial.Serial(port, BAUD, timeout=0.1)
