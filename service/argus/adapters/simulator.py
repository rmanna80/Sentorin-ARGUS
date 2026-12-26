"""Deterministic simulated inputs for the hardware-free demo.

The simulator produces raw-level data (bridge samples, face observations, audio blocks),
so the demo exercises the same conditioning, quality gates, baselines and review as a
live session. Everything it produces is labelled simulated end to end. Scenarios inject
realistic failures so the recovery flows can be tried without hardware.
"""
from __future__ import annotations
import math
import numpy as np
from ..conditioning.face import FaceObs
from .base import Adapter

SCENARIOS = {
    "clean": "All three simulated inputs behave well.",
    "face_lost": "The simulated face leaves the frame for most of the first quiet baseline, then returns.",
    "no_pulse_sensor": "No pulse/motion bridge is connected; camera and microphone are fine.",
    "motion_burst": "The simulated hand moves during the arithmetic task.",
    "second_face": "A second face enters the frame during the recognition task.",
}
PREROLL_S = 6.0     # stands in for the device-check period a live session has before its first prompt


class SimWorld:
    """Shared context: what the simulated participant is doing right now."""
    def __init__(self, seed: int = 1, scenario: str = "clean"):
        if scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}")
        self.seed, self.scenario = seed, scenario
        self.speaking = False
        self.load = 0
        self.step_type = ""
        self.attempt = 0
        self.t_in_step = 0.0
        self.step_duration = 1.0

    def set_context(self, *, step_type: str, speaking: bool, load: int, attempt: int, t_in_step: float, duration: float):
        self.step_type, self.speaking, self.load = step_type, speaking, load
        self.attempt, self.t_in_step, self.step_duration = attempt, t_in_step, duration

    def face_absent(self) -> bool:
        return (self.scenario == "face_lost" and self.step_type == "quiet_baseline" and self.attempt == 0
                and self.t_in_step >= 0.15 * self.step_duration)

    def moving(self) -> bool:
        return self.scenario == "motion_burst" and self.step_type == "arithmetic" and self.t_in_step >= 1.0

    def extra_face(self) -> bool:
        return self.scenario == "second_face" and self.step_type == "recognition" and self.t_in_step >= 1.0


class _SimAdapter(Adapter):
    kind = "simulated"
    rate = 10.0

    def __init__(self, world: SimWorld):
        super().__init__()
        self.world = world
        self.rng = np.random.default_rng(world.seed * 7919 + {"pulse": 1, "camera": 2, "audio": 3}[self.channel])
        self._next: float | None = None
        self.stats.nominal_hz = self.rate

    def start(self, now: float):
        super().start(now)
        if self._next is None:
            self._next = now - PREROLL_S
        else:
            self._next = now

    def poll(self, now: float) -> list:
        if self.state in ("starting", "ok") and self._next is not None:
            dt = 1.0 / self.rate
            n = 0
            while self._next <= now:
                self._put(self._make(self._next))
                self._next += dt
                n += 1
            if n:
                self.stats.arrived(now, n)
                for _ in range(min(n, 20)):
                    self.stats.interval(dt)
        return super().poll(now)

    def _make(self, T: float):
        raise NotImplementedError

    def meta(self) -> dict:
        return {**super().meta(), "simulated": True, "scenario": self.world.scenario, "seed": self.world.seed,
                "preroll_s": PREROLL_S}


class SimPulse(_SimAdapter):
    channel = "pulse"
    name = "simulated-bridge"
    rate = 100.0

    def __init__(self, world):
        super().__init__(world)
        self._phase = 0.0

    def _make(self, T: float):
        bpm = 68.0 + 3.0 * self.world.load + 2.0 * math.sin(T * 0.21)
        self._phase += 2 * math.pi * bpm / 60.0 / self.rate
        wave = math.sin(self._phase) + 0.35 * math.sin(2 * self._phase - 0.6)
        ir = 52000.0 + 620.0 * wave + self.rng.normal(0, 12.0)
        sd = 0.16 if self.world.moving() else 0.004
        ax, ay, az = self.rng.normal(0, sd), self.rng.normal(0, sd), 1.0 + self.rng.normal(0, sd)
        if self.world.moving():
            ir += self.rng.normal(0, 2500.0)
        return (T, ir, ax, ay, az, 0)


class SimCamera(_SimAdapter):
    channel = "camera"
    name = "simulated-camera"
    rate = 15.0

    def __init__(self, world):
        super().__init__(world)
        self._blink_at = None
        self._blink_len = 0.2

    def _make(self, T: float):
        if self._blink_at is None or T > self._blink_at + self._blink_len:
            if self._blink_at is None or T > self._blink_at + 1.0:
                self._blink_at = T + self.rng.uniform(2.0, 5.0)
                self._blink_len = self.rng.uniform(0.14, 0.28)
        if self.world.face_absent():
            return FaceObs(T, 0, brightness=118.0)
        if self.world.extra_face():
            return FaceObs(T, 2, brightness=118.0)
        blinking = self._blink_at <= T <= self._blink_at + self._blink_len
        eye = (0.05 if blinking else 0.29 + 0.02 * math.sin(T * 1.3)) + self.rng.normal(0, 0.004)
        mouth = (0.06 + 0.33 * abs(math.sin(T * 5.0))) if self.world.speaking else 0.047 + 0.008 * math.sin(T * 2.0)
        mouth = max(0.0, mouth + self.rng.normal(0, 0.004))
        n = lambda sd: float(self.rng.normal(0, sd))            # generated movement values: plausible sizes, no meaning
        return FaceObs(T, 1, max(0.0, eye), mouth,
                       4.0 * math.sin(T * 0.3), -3.0 + 2.0 * math.sin(T * 0.2), 0.5, 118.0,
                       face_px=96.0,
                       brow=0.290 + 0.006 * math.sin(T * 0.17) + n(0.003),
                       mouth_w=0.580 - 0.05 * mouth + 0.004 * math.sin(T * 0.4) + n(0.004),
                       lip_h=0.190 + 0.003 * math.sin(T * 0.23) + n(0.003),
                       jaw=0.760 + 0.22 * mouth + n(0.004),
                       gaze_h=0.03 * math.sin(T * 0.55) + n(0.006),
                       gaze_v=-0.060 + 0.015 * math.sin(T * 0.37) + n(0.006))


class SimAudio(_SimAdapter):
    channel = "audio"
    name = "simulated-microphone"
    rate = 20.0

    def _make(self, T: float):
        floor_db = -63.0 + self.rng.normal(0, 1.2)
        if self.world.speaking and math.sin(T * 6.5) > -0.55:        # syllable bursts with short gaps
            db, band = -27.0 + 5.0 * math.sin(T * 9.0) + self.rng.normal(0, 1.5), 0.72
        else:
            db, band = floor_db, 0.18
        rms = 10 ** (db / 20.0)
        return (T, 1.0 / self.rate, rms, min(0.98, rms * 3.2), 0.0, band)


def build(world: SimWorld) -> dict:
    adapters = {"camera": SimCamera(world), "audio": SimAudio(world)}
    if world.scenario != "no_pulse_sensor":
        adapters["pulse"] = SimPulse(world)
    return adapters
