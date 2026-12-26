"""Test doubles and helpers. These live only under tests/: the product has no way to feed
scripted data into a live session."""
from __future__ import annotations
import math
from argus import protocol
from argus.adapters.base import Adapter
from argus.adapters.serial_bridge import SerialBridgeAdapter
from argus.conditioning.face import FaceObs
from argus.session import Engine
from argus.timebase import ManualClock


class ScriptedCamera(Adapter):
    """A 'live' camera fixture. `face(t)` returns the number of faces visible at host time t."""
    channel, kind, name, rate = "camera", "live", "fixture-camera", 15.0

    def __init__(self, face=lambda T: 1, pose=lambda T: (2.0, -1.0), hidden=lambda T: False):
        super().__init__()
        self.face, self.pose, self.hidden, self._next, self.cleaned = face, pose, hidden, None, False

    def start(self, now):
        super().start(now)
        self._next = now

    def poll(self, now):
        while self.state in ("starting", "ok") and self._next is not None and self._next <= now:
            T = self._next
            n = self.face(T)
            yaw, pitch = self.pose(T)
            self._put(FaceObs(T, n, 0.30 + 0.01 * math.sin(T), 0.05, yaw, pitch, 0.0, 120.0, 96.0, 0.29, 0.58, 0.19, 0.76, 0.0, -0.06,
                              hidden=bool(self.hidden(T))) if n == 1 else FaceObs(T, n, brightness=120.0))
            self.stats.arrived(T)
            self._next += 1 / self.rate
        return super().poll(now)

    def cleanup(self):
        self.cleaned = True
        super().cleanup()


class ScriptedMic(Adapter):
    """A 'live' microphone fixture delivering a steady room level; `level(t)` in dBFS."""
    channel, kind, name, rate = "audio", "live", "fixture-microphone", 20.0

    def __init__(self, level=lambda T: -52.0, rms=None, voice=None):
        super().__init__()
        self.level, self.rms, self._next, self.cleaned = level, rms, None, False
        self.voice = voice                      # voice(T) -> True while someone is talking (sends the band and pitch a voice has)

    def start(self, now):
        super().start(now)
        self._next = now

    def poll(self, now):
        while self.state in ("starting", "ok") and self._next is not None and self._next <= now:
            T = self._next
            rms = self.rms(T) if self.rms else 10 ** ((self.level(T) + 0.8 * math.sin(T * 3)) / 20)
            if self.voice is not None:
                on = bool(self.voice(T))
                self._put((T, 1 / self.rate, 0.05 if on else 0.002, 0.15 if on else 0.006, 0.0, 0.6 if on else 0.2, 0.9 if on else 0.1))
            else:
                self._put((T, 1 / self.rate, rms, min(1.0, rms * 3), 0.0, 0.2))
            self.stats.arrived(T)
            self._next += 1 / self.rate
        return super().poll(now)

    def cleanup(self):
        self.cleaned = True
        super().cleanup()


class Rig:
    def __init__(self, camera=None, mic=None, pulse=None, start=1000.0):
        self.clock = ManualClock(start)
        self.made: dict[str, Adapter] = {}
        self._given = {"camera": camera, "audio": mic, "pulse": pulse}
        self.engine = Engine(self.clock, live_factory=self._factory)

    def _factory(self, channel):
        a = self._given.get(channel) or {"camera": ScriptedCamera, "audio": ScriptedMic}.get(channel, lambda: SerialBridgeAdapter(self.clock))()
        self.made[channel] = a
        return a

    def run(self, seconds: float, dt: float = 0.1, until=None, answer=True):
        """Advances the clock in fixed steps. Stops early when `until(snapshot)` is true."""
        e = self.engine
        for _ in range(int(round(seconds / dt))):
            self.clock.advance(dt)
            e.tick()
            ev = e.event
            if answer and ev and ev.end is None and ev.step["options"] and ev.answer is None and ev.active_s(e.t()) >= 1.0:
                e.respond(ev.step["correct"] or ev.step["options"][0])
            if until and until(e):
                return True
        return False

    def run_until_state(self, *states, limit=600.0):
        assert self.run(limit, until=lambda e: e.state in states), f"never reached {states}; stuck in {self.engine.state}"

    def live(self, channels=("camera", "audio", "pulse"), template="standard", persistence=True, start=None):
        e = self.engine
        e.create_session("live", protocol.validate_template(protocol.BUILTINS[template]), seed=11)
        e.open_consent()
        e.set_consent(True, list(channels), persistence=persistence)
        for ch in (start if start is not None else channels):
            e.start_channel(ch)
        self.run(2.0)
        return e

    def demo(self, scenario="clean", template="demo-short", seed=7):
        e = self.engine
        e.create_session("demo", protocol.validate_template(protocol.BUILTINS[template]), scenario=scenario, seed=seed)
        e.begin()
        return e


def ev(doc, name):
    return next(e for e in doc["events"] if e["name"] == name)


class ScriptedPulse(Adapter):
    """A 'live' bridge fixture: clean PPG at `bpm(T)`; `moving(T)` adds hand motion."""
    channel, kind, name, rate = "pulse", "live", "fixture-bridge", 100.0

    def __init__(self, bpm=lambda T: 70.0, moving=lambda T: False):
        super().__init__()
        self.bpm, self.moving, self._next, self._phase = bpm, moving, None, 0.0

    def start(self, now):
        super().start(now)
        self._next = now

    def poll(self, now):
        while self.state in ("starting", "ok") and self._next is not None and self._next <= now:
            T = self._next
            self._phase += 2 * math.pi * self.bpm(T) / 60 / self.rate
            ax = 0.4 * math.sin(T * 40) if self.moving(T) else 0.0
            self._put((T, 50000 + 700 * math.sin(self._phase), ax, 0.0, 1.0, 0))
            self.stats.arrived(T)
            self._next += 1 / self.rate
        return super().poll(now)
