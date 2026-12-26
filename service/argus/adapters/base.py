"""Adapter contract shared by live, simulated and fixture inputs.

Lifecycle: discover -> configure -> start -> (poll, health)* -> stop -> cleanup.
`kind` is "live" or "simulated". The engine refuses to attach a simulated adapter to a
live session and a live adapter to a demo session, so a missing live channel can never
be filled with synthetic samples.
"""
from __future__ import annotations
import threading
from collections import deque
from dataclasses import dataclass, field
from ..timebase import StreamStats


@dataclass
class Health:
    state: str                 # off | starting | ok | lost | error
    detail: str = ""
    reason: str | None = None  # reason code when not ok
    stats: dict = field(default_factory=dict)


class Adapter:
    channel = ""
    kind = "live"
    name = "adapter"
    stale_after_s = 2.0

    def __init__(self):
        self.stats = StreamStats()
        self.state = "off"
        self.detail = ""
        self.reason: str | None = None
        self.config: dict = {}
        self._buf: deque = deque(maxlen=4000)      # bounded: a stalled consumer loses the oldest data
        self._lock = threading.Lock()
        self.closed = False

    # ---- lifecycle -----------------------------------------------------------------
    def discover(self) -> list[dict]:
        return []

    def configure(self, **cfg):
        self.config.update(cfg)

    def start(self, now: float):
        if self.closed:
            raise RuntimeError("adapter was cleaned up")
        if self.state in ("lost", "error"):
            self.stats.reconnects += 1
        self.stats.reset_window()
        self.stats.last_arrival = None
        self.state, self.detail, self.reason = "starting", "Waiting for data", None

    def stop(self):
        self.state, self.detail = "off", "Stopped"

    def cleanup(self):
        self.stop()
        self.closed = True
        with self._lock:
            self._buf.clear()

    def mark_lost(self, reason: str, detail: str):
        if self.state != "off":
            self.state, self.reason, self.detail = "lost", reason, detail

    # ---- data ----------------------------------------------------------------------
    def _put(self, item) -> bool:
        """Returns False when the adapter is not accepting data (stopped, lost or cleaned up)."""
        if self.closed or self.state not in ("starting", "ok"):
            return False
        with self._lock:
            if len(self._buf) == self._buf.maxlen:
                self.stats.dropped += 1
            self._buf.append(item)
            self.stats.max_queue = max(self.stats.max_queue, len(self._buf))
        return True

    def poll(self, now: float) -> list:
        with self._lock:
            items = list(self._buf)
            self._buf.clear()
        if items and self.state == "starting":
            self.state, self.detail = "ok", "Receiving data"
        return items

    def health(self, now: float) -> Health:
        state, detail, reason = self.state, self.detail, self.reason
        stale = self.stats.stale_s(now)
        if state == "ok" and stale is not None and stale > self.stale_after_s:
            detail, reason = f"No data for {stale:.1f} s", "stale"
        return Health(state, detail, reason, self.stats.public(now))

    def meta(self) -> dict:
        return {"adapter": self.name, "kind": self.kind, **{k: v for k, v in self.config.items() if k != "port_object"}}
