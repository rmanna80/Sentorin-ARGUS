"""The session engine: one explicit state machine that owns capture, prompts and review.

Flow: idle → setup → consent → device_check → quiet_baseline → speaking_baseline → tasks →
recovery → review → saved | discarded, with baseline_review, paused, failed and withdrawn.
"Degraded" is a condition on a capture state (a selected input is currently unusable),
not a separate state, so the prompt flow never forks on it.

Withdrawal wins over everything: it bumps the generation, closes every adapter, and drops
the session object. Anything that arrives afterwards (a queued frame, a late callback, a
pending device start) is checked against the generation or a closed adapter and discarded.
"""
from __future__ import annotations
import random
import secrets
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from . import nexus_link, protocol
from .adapters import simulator
from .adapters.base import Adapter
from .adapters.ingest import AudioIngestAdapter, CameraIngestAdapter
from .adapters.serial_bridge import SerialBridgeAdapter
from .conditioning.audio import AudioProcessor, transcriber_status
from .conditioning.face import FaceProcessor
from .conditioning.ppg import PulseProcessor
from .features import CHANNELS, CHANNEL_LABELS, ENABLED, FEATURES, HOP_S, by_channel
from .reasons import explain
from .review import (BaselineManager, Event, KEY_FEATURES, Sample, attribute, build_document, measure_event,
                     REFERENCE_LABELS)
from .timebase import Clock

CAPTURE_STATES = {"device_check", "quiet_baseline", "speaking_baseline", "tasks", "recovery", "baseline_review", "paused"}
RUN_STATES = {"quiet_baseline", "speaking_baseline", "tasks", "recovery"}
OPERATOR_VOICE_MAX_S = 60.0     # a held 'I am speaking' marker is released after this long
_RUN = RUN_STATES | {"baseline_review", "paused", "review", "failed", "withdrawn"}
TRANSITIONS: dict[str, set[str]] = {
    "idle": {"setup", "review"},                       # review: opening an import or a saved session
    "setup": {"consent", "device_check", "idle", "withdrawn"},
    "consent": {"device_check", "idle", "withdrawn"},
    "device_check": RUN_STATES | {"idle", "failed", "withdrawn", "paused"},
    "quiet_baseline": _RUN, "speaking_baseline": _RUN, "tasks": _RUN, "recovery": _RUN,
    "baseline_review": RUN_STATES | {"paused", "review", "failed", "withdrawn"},
    "paused": RUN_STATES | {"baseline_review", "device_check", "review", "withdrawn", "failed"},
    "review": {"saved", "discarded", "withdrawn", "idle"},
    "saved": {"idle", "discarded", "setup", "review"},
    "discarded": {"idle", "setup", "review"},
    "failed": {"idle", "review", "withdrawn", "setup"},
    "withdrawn": {"idle", "setup", "review"},
}
LOAD = {"arithmetic": 2, "recognition": 1, "challenge": 2, "speaking_baseline": 1}
EMIT_DELAY_S = 0.25      # how long a grid point waits for late-arriving live data before it is computed


class EngineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class SessionData:
    id: str
    pseudonym: str
    mode: str                              # demo | live | imported | history
    template_summary: dict
    template_json: dict | None
    seed: int
    steps: list
    created_utc: str
    scenario: str = "clean"
    consent: dict | None = None
    case_reference: dict | None = None     # where an interview record belongs in NEXUS; routing only
    began_utc: str | None = None           # wall clock at the first prompt and at the end: identification, never timing
    ended_utc: str | None = None
    events: list = field(default_factory=list)
    samples: list = field(default_factory=list)
    notices: list = field(default_factory=list)
    annotations: list = field(default_factory=list)
    operator_voice: list = field(default_factory=list)   # [start_s, end_s | None]: stretches the operator marked as their own voice
    baselines: BaselineManager = field(default_factory=BaselineManager)
    static_doc: dict | None = None         # imported / history: shown as recorded, never recomputed
    history_id: str | None = None


class Engine:
    def __init__(self, clock: Clock | None = None, temp_root: Path | None = None, live_factory=None, face_worker=None):
        self.clock = clock or Clock()
        self.temp_root = temp_root
        self.live_factory = live_factory or self._default_live
        self.face_worker = face_worker
        self.state = "idle"
        self.generation = 0
        self.s: SessionData | None = None
        self.last_withdrawal: dict | None = None
        self._reset_runtime()

    # ------------------------------------------------------------------ plumbing
    def _reset_runtime(self):
        self.adapters: dict[str, Adapter] = {}
        self.proc = {"pulse": PulseProcessor(), "camera": FaceProcessor(), "audio": AudioProcessor()}
        self.world: simulator.SimWorld | None = None
        self.origin: float | None = None
        self.next_emit: float | None = None
        self.step_index = -1
        self.event: Event | None = None
        self.resume_state: str | None = None
        self.pause_reason: str | None = None
        self.pause_T: float | None = None
        self.paused_adapters: list[str] = []
        self.pending_review: dict | None = None
        self.waived: set[str] = set()
        self.latest: dict[str, Sample] = {}
        self.recent: dict[str, list] = {}
        self.device_meta: dict = {}
        self._doc_cache: dict | None = None
        self._lost_noted: set[str] = set()
        self._blink_cache: list = []

    def _default_live(self, channel: str) -> Adapter:
        return {"camera": CameraIngestAdapter, "audio": AudioIngestAdapter}[channel]() if channel != "pulse" \
            else SerialBridgeAdapter(self.clock)

    def _go(self, new: str):
        if new not in TRANSITIONS.get(self.state, set()):
            raise EngineError("bad_transition", f"Cannot go from {self.state} to {new}.")
        if new not in RUN_STATES:
            self._close_operator_voice()                   # the 'I am speaking' marker never outlives the prompts
        self.state = new

    def _need(self, *states: str):
        if self.state not in states:
            raise EngineError("bad_state", f"Not available while {self.state.replace('_', ' ')}.")

    def t(self, T: float | None = None) -> float:
        return (self.clock.now() if T is None else T) - (self.origin or 0.0)

    def notice(self, level: str, code: str, message: str, channel: str | None = None):
        n = self.s.notices
        if n and n[-1]["code"] == code and n[-1].get("channel") == channel:
            return
        n.append({"t": round(self.t(), 2) if self.origin else None, "level": level, "code": code,
                  "channel": channel, "message": message})

    def selected(self) -> dict[str, str | None]:
        """channel -> None when part of this session, else the reason code it is not."""
        s = self.s
        if s.mode == "demo":
            return {ch: None for ch in CHANNELS}
        chans = (s.consent or {}).get("channels", [])
        return {ch: None if ch in chans else "not_selected" for ch in CHANNELS}

    def in_use(self) -> list[str]:
        return [ch for ch, off in self.selected().items() if off is None]

    # ------------------------------------------------------------------ lifecycle
    def create_session(self, mode: str, template: protocol.Template, scenario: str = "clean",
                       pseudonym: str | None = None, seed: int | None = None, case_reference: dict | None = None) -> dict:
        if self.state == "review" and self.s and self.s.mode in ("demo", "live"):
            raise EngineError("session_open", "Save or discard the current session first.")
        self._need("idle", "review", "saved", "discarded", "withdrawn", "failed")
        if mode not in ("demo", "live"):
            raise EngineError("bad_mode", "Mode must be demo or live.")
        if mode == "live" and scenario != "clean":
            raise EngineError("bad_mode", "Scenarios are simulations and cannot be used in a live session.")
        self._teardown()
        seed = seed if seed is not None else (template.seed if template.seed is not None else secrets.randbelow(2**31))
        self.s = SessionData(
            id=secrets.token_hex(8), pseudonym=(pseudonym or f"P-{secrets.token_hex(3).upper()}")[:40], mode=mode,
            template_summary=template.summary(), template_json=template.to_json(), seed=seed,
            steps=protocol.resolve(template, seed), created_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            scenario=scenario, case_reference=nexus_link.clean_case_reference(case_reference) if case_reference else None)
        self.state = "idle"
        self._go("setup")
        if mode == "demo":
            self.world = simulator.SimWorld(seed=random.Random(seed).randrange(1, 10**6), scenario=scenario)
        return self.snapshot()

    def open_consent(self):
        self._need("setup")
        if self.s.mode != "live":
            raise EngineError("bad_mode", "The demo uses generated signals; there is nothing to consent to capture.")
        self._go("consent")

    def set_consent(self, agree: bool, channels: list[str], transcription: bool = False, persistence: bool = False,
                    case_record: bool = False):
        self._need("consent")
        channels = [c for c in CHANNELS if c in set(channels)]
        if not agree or not channels:
            self._teardown()
            self.state = "idle"
            return
        self.s.consent = {"agreed": True, "at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          "channels": channels, "transcription": bool(transcription), "persistence": bool(persistence),
                          "processing": "local only", "raw_recording": False, "version": 3,
                          "case_record": bool(case_record),      # may an interview record (no measurements) be filed with a case?
                          "transcriber": transcriber_status() if transcription else None}
        for ch in channels:
            a = self.live_factory(ch)
            if a.kind != "live":
                raise EngineError("isolation", "A simulated input cannot be attached to a live session.")
            self.adapters[ch] = a
        self._go("device_check")
        self.origin = self.clock.now()
        self.next_emit = self.origin + HOP_S

    def discover(self, channel: str) -> list[dict]:
        a = self.adapters.get(channel)
        return a.discover() if a else []

    def start_channel(self, channel: str, **cfg) -> dict:
        """Starts or restarts one consented input. This is the only way capture (re)starts."""
        self._need(*CAPTURE_STATES)
        if self.s.mode != "live":
            raise EngineError("bad_mode", "Devices are only used in live sessions.")
        a = self.adapters.get(channel)
        if a is None:
            raise EngineError("not_consented", f"{CHANNEL_LABELS.get(channel, channel)} was not selected at consent.")
        if self.state == "paused" and self.pause_reason == "hidden":
            raise EngineError("paused", "Resume the session before restarting devices.")
        if a.state in ("starting", "ok"):
            a.stop()                                   # restarting a running input
        a.configure(**cfg)
        self.proc[channel].clear()
        self.recent.pop(channel, None)
        a.start(self.clock.now())
        self._lost_noted.discard(channel)
        self.waived.discard(channel)
        return {"state": a.state, "detail": a.detail, "reason": a.reason}

    def stop_channel(self, channel: str):
        a = self.adapters.get(channel)
        if a:
            a.stop()

    def channel_lost(self, channel: str, reason: str = "channel_interrupted", detail: str = ""):
        a = self.adapters.get(channel)
        if a and a.state in ("starting", "ok"):
            a.mark_lost(reason if reason in ("channel_interrupted", "permission_denied") else "channel_interrupted",
                        detail[:120] or "The device stopped")

    def begin(self):
        s = self.s
        if s is None:
            raise EngineError("no_session", "Create a session first.")
        now = self.clock.now()
        if s.mode == "demo":
            self._need("setup")
            for ch, a in simulator.build(self.world).items():
                self.adapters[ch] = a
                a.start(now)
            self._go("device_check")
        else:
            self._need("device_check")
            self.tick()
            if not any(a.state == "ok" for a in self.adapters.values()):
                raise EngineError("no_devices", "No selected device is delivering data yet. Check the devices and retry.")
        self.origin = now
        s.began_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.next_emit = now + HOP_S
        s.samples.clear()
        self.latest.clear()
        self.recent.clear()
        self._start_step(0)

    # ------------------------------------------------------------------ steps
    def _start_step(self, index: int, kind: str = "step", channels: list[str] | None = None, duration: float | None = None):
        s = self.s
        step = s.steps[index]
        attempt = sum(1 for e in s.events if e.step_index == index and e.kind != "baseline_extend") if kind != "step" else 0
        now = self.clock.now()
        self.step_index = index
        self.event = Event(index=len(s.events), step_index=index, step=step, kind=kind, channels=channels, attempt=attempt,
                           start=self.t(now), host_start=now, duration_s=float(duration or step["duration_s"]))
        s.events.append(self.event)
        new = protocol.STATE_FOR.get(step["type"], "tasks")
        if self.state != new:
            self._go(new)
        self._doc_cache = None

    def remaining(self) -> float | None:
        if not self.event or self.event.end is not None:
            return None
        return max(0.0, self.event.duration_s - self.event.active_s(self.t()))

    def respond(self, answer: str):
        self._need(*RUN_STATES)
        ev = self.event
        if not ev.step["options"] or answer not in ev.step["options"]:
            raise EngineError("bad_answer", "That is not one of the options shown.")
        if ev.answer is not None:
            raise EngineError("answered", "An answer was already recorded for this prompt.")
        ev.answer = answer
        ev.latency_s = round(ev.active_s(self.t()), 3)

    def skip(self):
        self._need(*RUN_STATES)
        self._complete("skipped")

    def end(self):
        """Ordinary end-and-review. Keeps what was collected."""
        self._need(*RUN_STATES, "baseline_review", "paused", "device_check")
        if self.state == "paused":
            self._close_pause()
        if self.event and self.event.end is None:
            self._complete("ended")
        else:
            self._finish()

    def _complete(self, status: str):
        s, ev = self.s, self.event
        now = self.clock.now()
        ev.end, ev.status = self.t(now), status
        if "audio" in self.in_use():
            ev.speech = self.proc["audio"].speech_stats(ev.host_start, now, [(self.origin + a, self.origin + b) for a, b in ev.pauses],
                                                        self._operator_host(now))
        self._doc_cache = None
        step = ev.step
        ref = protocol.BASELINE_REFERENCE.get(step["type"])
        if ref:
            self._flush_trailing(ev)
            chans = ev.channels or self.in_use()
            s.baselines.register(ref, ev, [f.id for ch in chans for f in by_channel(ch)])
            s.baselines.compute(ref, s.events, attribute(s.samples, s.events), self.selected())
            if status != "ended":
                weak = s.baselines.weak_channels(ref, [c for c in (ev.channels or self.in_use()) if c not in self.waived])
                if weak:
                    parts = []
                    for w in weak:
                        rej = next(iter(w["features"][0].get("rejections") or {}), None)
                        share = (w["features"][0].get("rejections") or {}).get(rej)
                        why = f"{explain(rej).rstrip('.')} ({round(100 * share)}% of the window)" if rej else \
                            explain((w["features"][0].get("reasons") or ["baseline_unavailable"])[0]).rstrip(".")
                        parts.append(f"{w['label']}: {why}")
                    self.notice("warning", f"baseline_weak_{ref}_{ev.index}",
                                f"{REFERENCE_LABELS[ref].capitalize()} baseline not usable. " + ". ".join(parts) + ".")
                    self.pending_review = {"reference": ref, "step_index": ev.step_index, "weak": weak,
                                           "ok": [c for c in self.in_use() if c not in {w['channel'] for w in weak}],
                                           "attempts": ev.attempt + 1}
                    self._go("baseline_review")
                    self.event = None
                    return
        if status == "ended":
            return self._finish()
        self._advance(ev)

    def _flush_trailing(self, ev: Event):
        """Emit the grid points up to the event end so a baseline is judged on everything it covered."""
        self._emit(self.clock.now(), flush=True)

    def _advance(self, ev: Event):
        s = self.s
        step = ev.step
        target = None
        correct = step["correct"]
        for tr in step["transitions"]:
            hit = {"correct": ev.answer is not None and correct is not None and ev.answer == correct,
                   "incorrect": ev.answer is not None and correct is not None and ev.answer != correct,
                   "no_response": ev.answer is None and ev.status == "finished",
                   "skipped": ev.status == "skipped",
                   "answer": ev.answer is not None and ev.answer == tr.get("equals")}[tr["on"]]
            if hit:
                target = next(i for i, st in enumerate(s.steps) if st["id"] == tr["goto"])
                break
        nxt = target if target is not None else ev.step_index + 1
        if nxt >= len(s.steps):
            return self._finish()
        self._start_step(nxt)

    def baseline_decision(self, action: str, channels: list[str] | None = None, seconds: float | None = None):
        self._need("baseline_review")
        pr = self.pending_review
        weak = [w["channel"] for w in pr["weak"]]
        chosen = [c for c in (channels or weak) if c in weak]
        if action == "continue":
            self.waived.update(weak)
            names = ", ".join(CHANNEL_LABELS[c].lower() for c in weak)
            self.notice("info", "baseline_continue", f"Continuing without a {REFERENCE_LABELS[pr['reference']]} baseline for {names}; "
                        "their changes will be shown as unavailable.")
            self.pending_review = None
            last = next(e for e in reversed(self.s.events) if e.step_index == pr["step_index"])
            return self._advance(last)
        if action not in ("retry", "extend") or not chosen:
            raise EngineError("bad_decision", "Choose retry, extend or continue, and at least one weak channel.")
        self.waived.update(c for c in weak if c not in chosen)
        self.pending_review = None
        dur = None if seconds is None else max(3.0, min(600.0, float(seconds)))
        self._start_step(pr["step_index"], "baseline_retry" if action == "retry" else "baseline_extend", chosen, dur)

    def _finish(self):
        if self.adapters and self.s is not None and self.state in CAPTURE_STATES:
            self._emit(self.clock.now(), flush=True)          # the last grid points before the devices go
        self._release_devices()
        self.event = None
        self.pending_review = None
        if self.s.ended_utc is None:
            self.s.ended_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not self.s.events:
            self._teardown()
            self.state = "idle"
            return
        if self.state != "review":
            self._go("review")
        self._doc_cache = None

    # ------------------------------------------------------------------ pause / resume
    def pause(self, reason: str = "user"):
        self._need(*RUN_STATES, "baseline_review", "device_check")
        reason = "hidden" if reason == "hidden" else "user"
        if reason == "hidden" and self.s.mode != "live":
            return                                        # nothing is being captured in the demo
        self.resume_state, self.pause_reason = self.state, reason
        self.pause_T = self.clock.now()
        if self.event and self.event.end is None:
            self.event.pauses.append([self.t(), None])
        self._go("paused")
        if reason == "hidden":
            self.paused_adapters = [ch for ch, a in self.adapters.items() if a.state in ("starting", "ok")]
            for ch in self.paused_adapters:
                self.adapters[ch].stop()
                self.proc[ch].clear()
            self.notice("warning", "hidden", "Capture stopped because the window was hidden or minimized. "
                        "Nothing restarts until you choose Resume.")

    def _close_pause(self):
        if self.event and self.event.pauses and self.event.pauses[-1][1] is None:
            self.event.pauses[-1][1] = self.t()

    def resume(self):
        """Explicit, visible restart. Devices stopped by a hidden-window pause come back as 'starting'."""
        self._need("paused")
        self._close_pause()
        now = self.clock.now()
        for ch in self.paused_adapters:
            self.adapters[ch].start(now)
        self.paused_adapters = []
        self.state = self.resume_state
        self.resume_state = self.pause_reason = None

    def annotate(self, text: str):
        if self.s is None or self.s.static_doc is not None:
            raise EngineError("bad_state", "Annotations can be added during a session or its review.")
        text = "".join(c for c in str(text) if c >= " " or c == "\n").strip()[:500]
        if text:
            self.s.annotations.append({"t": round(self.t(), 2) if self.state != "review" else None,
                                       "event_index": self.event.index if self.event else None, "text": text})
            self._doc_cache = None

    def operator_voice(self, on: bool):
        """The operator holds this while they speak, so their voice is not counted as the participant's.
        A marker, not a detector: nothing decides whose voice it is."""
        if not on:
            return self._close_operator_voice()            # letting go is always allowed
        self._need(*RUN_STATES)
        if "audio" not in self.in_use():
            raise EngineError("bad_state", "The microphone is not in use in this session.")
        marks = self.s.operator_voice
        if not (marks and marks[-1][1] is None):
            marks.append([round(self.t(), 3), None])
            self._doc_cache = None

    def _close_operator_voice(self):
        marks = self.s.operator_voice if self.s else []
        if marks and marks[-1][1] is None:
            marks[-1][1] = round(max(self.t(), marks[-1][0]), 3)
            self._doc_cache = None

    def _operator_host(self, now: float) -> list[tuple[float, float]]:
        return [(self.origin + a, now if b is None else self.origin + b) for a, b in (self.s.operator_voice if self.s else [])]

    # ------------------------------------------------------------------ withdrawal / teardown
    @property
    def _blinks(self) -> list:
        if self.proc["camera"].blinks:
            self._blink_cache = sorted((round(self.t(T), 3), round(d)) for T, d in self.proc["camera"].blinks)
        return getattr(self, "_blink_cache", [])

    def _release_devices(self):
        self.device_meta = self._devices_doc() if self.adapters else self.device_meta
        if self.face_worker:
            self.face_worker.flush()
        for a in self.adapters.values():
            a.cleanup()
        self.adapters = {}

    def _teardown(self):
        self._release_devices()
        if self.temp_root and self.s:
            shutil.rmtree(self.temp_root / self.s.id, ignore_errors=True)
        self.s = None
        self._reset_runtime()

    def withdraw(self) -> dict:
        """One action: stop capture everywhere and discard everything not already exported."""
        had = self.s is not None
        self.generation += 1
        mode = self.s.mode if had else None
        self._teardown()
        self.state = "withdrawn"
        self.last_withdrawal = {"at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "had_session": had,
                                "mode": mode, "note": "Capture stopped and unsaved session data was discarded. "
                                "Files you exported earlier stay where you saved them and cannot be recalled."}
        return self.last_withdrawal

    def discard(self):
        self._need("review", "saved", "failed", "discarded", "withdrawn", "setup", "consent", "device_check")
        self.generation += 1
        self._teardown()
        self.state = "idle"

    def fail(self, detail: str):
        """A processing fault the session cannot continue through. Capture stops; what was collected stays reviewable."""
        self._need(*CAPTURE_STATES)
        if self.state == "paused":
            self._close_pause()
        if self.event and self.event.end is None:
            self.event.end, self.event.status = self.t(), "ended"
        self.notice("error", "failed", f"The session stopped because of a processing fault ({detail[:80]}). "
                    "Capture is off. What was collected up to that point is shown; nothing was estimated.")
        self._release_devices()
        self.event = None
        self.pending_review = None
        if self.s.ended_utc is None:
            self.s.ended_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not self.s.events:
            self._teardown()
            self.state = "idle"
            return
        self._go("failed")
        self._doc_cache = None

    def mark_saved(self, history_id: str):
        self._need("review")
        self.s.history_id = history_id
        self._go("saved")

    def open_document(self, doc: dict, mode: str):
        """Review-only: an import or a saved session. No adapter is created; capture cannot start from here."""
        if self.state == "review" and self.s and self.s.mode in ("demo", "live"):
            raise EngineError("session_open", "Save or discard the current session first.")
        self._need("idle", "review", "saved", "discarded", "withdrawn", "failed")
        self._teardown()
        sm = doc.get("session", {})
        self.s = SessionData(id=sm.get("id") or secrets.token_hex(8), pseudonym=sm.get("pseudonym") or "unknown", mode=mode,
                             template_summary=sm.get("template") or {}, template_json=None, seed=0, steps=[],
                             created_utc=sm.get("created_utc") or "unknown", static_doc=doc)
        self.state = "review"

    # ------------------------------------------------------------------ ingest (live)
    def _accepting(self, channel: str) -> Adapter | None:
        s = self.s
        if s is None or s.mode != "live" or self.state not in CAPTURE_STATES:
            return None
        if self.state == "paused" and self.pause_reason == "hidden":
            return None
        return self.adapters.get(channel)

    def ingest_frame(self, jpeg: bytes, client_ms: float) -> bool:
        a = self._accepting("camera")
        if a is None or self.face_worker is None:
            return False
        return self.face_worker.submit(a, jpeg, client_ms)

    def ingest_audio(self, blocks: list[dict], sample_rate: float | None = None) -> bool:
        a = self._accepting("audio")
        if a is None:
            return False
        if sample_rate:
            a.config["sample_rate_hz"] = float(sample_rate)
        return a.push_blocks(blocks, self.clock.now())

    # ------------------------------------------------------------------ tick
    def tick(self):
        s = self.s
        if s is None or self.state not in CAPTURE_STATES or s.static_doc is not None:
            return
        now = self.clock.now()
        if self.world is not None:
            ev = self.event if self.event and self.event.end is None else None
            self.world.set_context(step_type=ev.step["type"] if ev else "", speaking=bool(ev and ev.step["spoken"]),
                                   load=LOAD.get(ev.step["type"], 0) if ev else 0, attempt=ev.attempt if ev else 0,
                                   t_in_step=ev.active_s(self.t(now)) if ev else 0.0, duration=ev.duration_s if ev else 1.0)
        hidden = self.state == "paused" and self.pause_reason == "hidden"
        for ch, a in self.adapters.items():
            items = a.poll(now)
            if items and not hidden:
                self.proc[ch].feed(items)
            if a.state == "lost" and ch not in self._lost_noted:
                self._lost_noted.add(ch)
                self.notice("warning", "channel_lost", f"{CHANNEL_LABELS[ch]} stopped: {a.detail}. "
                            "It stays off until you retry it.", ch)
        if self.face_worker is not None and isinstance(self.adapters.get("camera"), CameraIngestAdapter):
            self.proc["camera"].service_ok = self.face_worker.error is None      # live camera only; the demo needs no model
        if not hidden:
            self._emit(now)
        if self.state in RUN_STATES and self.event and self.remaining() <= 1e-9:
            self._complete("finished")

    def _emit(self, now: float, flush: bool = False):
        """Computes every grid point that is due. Live inputs arrive a little late and in bursts, so a grid
        point is computed EMIT_DELAY_S after its time; `flush` computes right up to now (end of a baseline)."""
        if self.next_emit is None:
            return
        s = self.s
        horizon = now if flush else now - EMIT_DELAY_S
        marks = self._operator_host(now)
        if s.operator_voice and s.operator_voice[-1][1] is None and self.t(now) - s.operator_voice[-1][0] > OPERATOR_VOICE_MAX_S:
            self.notice("info", "operator_voice_released", f"The 'I am speaking' marker was released after {OPERATOR_VOICE_MAX_S:.0f} s.")
            self._close_operator_voice()
        while self.next_emit <= horizon + 1e-9:
            T = self.next_emit
            paused = self.state == "paused" and self.pause_T is not None and T > self.pause_T
            self.next_emit += HOP_S
            for ch in self.in_use():
                a = self.adapters.get(ch)
                if a is None or a.state in ("off", "error", "lost"):
                    reason = (a.reason if a and a.reason else "channel_interrupted" if a and a.state == "lost" else "no_device")
                    res = {f.id: (None, 0.0, (reason,), T - f.window_s, T) for f in by_channel(ch)}
                else:
                    res = self.proc[ch].compute(T)
                for fid, (value, q, reasons, t0, t1) in res.items():
                    if fid not in FEATURES or not FEATURES[fid].enabled:
                        continue
                    if paused:
                        value, q, reasons = None, 0.0, ("capture_paused",)
                    elif ch == "audio" and any(a0 < T and b0 > t0 for a0, b0 in marks):
                        value, q, reasons = None, 0.0, ("operator_speaking",)   # the window holds the operator's marked voice
                    smp = Sample(self.t(T), fid, value, float(q or 0.0), tuple(reasons), self.t(t0), self.t(t1))
                    self.latest[fid] = smp
                    if fid == KEY_FEATURES[ch][0]:
                        self.recent[ch] = (self.recent.get(ch, []) + [None if value is not None else (reasons[0] if reasons else "unknown")])[-4:]
                    if self.state != "device_check":
                        s.samples.append(smp)

    # ------------------------------------------------------------------ views
    def channel_status(self) -> dict:
        out = {}
        now = self.clock.now()
        sel = self.selected() if self.s else {}
        for ch in CHANNELS:
            off = sel.get(ch, "not_selected")
            a = self.adapters.get(ch)
            if off:
                out[ch] = {"label": CHANNEL_LABELS[ch], "selected": False, "status": "off", "reason": off, "text": "Not selected"}
                continue
            h = a.health(now) if a else None
            key = self.latest.get(KEY_FEATURES[ch][0])
            if a is None or h.state in ("off", "error", "lost"):
                reason = (h.reason if h and h.reason else "no_device")
                status, text = "unavailable", (h.detail if h and h.detail else explain(reason))
            elif h.state == "starting":
                status, reason, text = "starting", "collecting", "Waiting for data"
            elif h.reason == "stale":
                status, reason, text = "unavailable", "stale", h.detail
            elif len(self.recent.get(ch, [])) < 4 and all(r is not None for r in self.recent.get(ch, [])):
                status, reason, text = "starting", "collecting", "Waiting for the first usable reading"    # just (re)started
            elif key is not None and sum(r is not None for r in self.recent.get(ch, [])) > len(self.recent.get(ch, [])) / 2:
                bad = [r for r in self.recent[ch] if r is not None]      # most of the last 2 s unusable: one late window does not flip the status
                reason = max(set(bad), key=bad.count)
                status, text = "limited", explain(reason)
            else:
                status, reason, text = "ok", None, "Receiving usable data"
            out[ch] = {"label": CHANNEL_LABELS[ch], "selected": True, "status": status, "reason": reason, "text": text,
                       "adapter": a.name if a else None, "kind": a.kind if a else None, "health": h.stats if h else None,
                       "waived": ch in self.waived}
        return out

    def _devices_doc(self) -> dict:
        now = self.clock.now()
        out = {ch: {**a.meta(), "state": a.state, "stats": a.health(now).stats} for ch, a in self.adapters.items()}
        if self.face_worker is not None and "camera" in out and self.face_worker.latency_ms:
            lat = sorted(self.face_worker.latency_ms)
            out["camera"]["processing_latency_ms"] = {"median": round(lat[len(lat) // 2], 1), "max": round(lat[-1], 1)}
            out["camera"]["frames_dropped_stale"] = self.face_worker.dropped
        return out

    def snapshot(self) -> dict:
        s = self.s
        base = {"state": self.state, "generation": self.generation, "capture_active": False, "session": None,
                "last_withdrawal": self.last_withdrawal if self.state == "withdrawn" else None}
        if s is None:
            return base
        chans = self.channel_status() if s.static_doc is None else {}
        live_capture = s.mode == "live" and any(a.state in ("starting", "ok") for a in self.adapters.values())
        ev = self.event if self.event and self.event.end is None else None
        degraded = self.state in CAPTURE_STATES and any(c["selected"] and c["status"] not in ("ok", "starting") and not c.get("waived")
                                                        for c in chans.values())
        step = None
        if ev:
            st = ev.step
            step = {"index": ev.step_index, "total": len(s.steps), "event_index": ev.index, "id": st["id"], "type": st["type"],
                    "name": st["name"] if ev.kind == "step" else f"{st['name']} · {'retry' if ev.kind == 'baseline_retry' else 'extension'}",
                    "prompt": st["prompt"], "guide": st["guide"], "options": st["options"] if ev.answer is None else None,
                    "answered": ev.answer is not None, "duration_s": ev.duration_s, "remaining_s": round(self.remaining(), 2),
                    "elapsed_s": round(ev.active_s(self.t()), 2), "spoken": st["spoken"], "kind": ev.kind, "channels": ev.channels,
                    "comparison_baseline": st["comparison_baseline"]}
        latest = {}
        ref = ev.step["comparison_baseline"] if ev else "quiet_rest"
        for fid, smp in self.latest.items():
            b = s.baselines.entries[ref].get(fid, {}).get("value")
            latest[fid] = {"value": smp.value, "quality": smp.quality, "reason": smp.reasons[0] if smp.reasons else None,
                           "baseline": b, "change": None if smp.value is None or b is None else round(smp.value - b, 4), "t": round(smp.t, 2)}
        return {**base,
                "condition": "degraded" if degraded else "normal",
                "capture_active": live_capture, "simulated": s.mode == "demo",
                "paused": {"reason": self.pause_reason, "resume_state": self.resume_state} if self.state == "paused" else None,
                "session": {"id": s.id, "pseudonym": s.pseudonym, "mode": s.mode, "scenario": s.scenario,
                            "template": s.template_summary, "created_utc": s.created_utc, "consent": s.consent,
                            "history_id": s.history_id, "static": s.static_doc is not None,
                            "case_reference": s.case_reference,
                            "steps": [{"id": x["id"], "name": x["name"], "type": x["type"], "duration_s": x["duration_s"]} for x in s.steps]},
                "elapsed_s": round(self.t(), 2) if self.origin and self.state in CAPTURE_STATES else None,
                "operator_voice": bool(s.operator_voice and s.operator_voice[-1][1] is None),
                "step": step, "channels": chans, "latest": latest, "comparison_reference": ref,
                "baseline_review": self.pending_review, "notices": s.notices[-8:], "sample_count": len(s.samples),
                "events_done": sum(1 for e in s.events if e.end is not None),
                "timeline": [{"index": e.index, "name": e.step["name"] + ("" if e.kind == "step" else " ↻"), "start_s": round(e.start, 2),
                              "end_s": None if e.end is None else round(e.end, 2), "status": e.status} for e in s.events]}

    def document(self) -> dict:
        s = self.s
        if s is None:
            raise EngineError("no_session", "There is no session to show.")
        if s.static_doc is not None:
            return s.static_doc
        if self._doc_cache is not None and self.state in ("review", "saved", "failed"):
            return self._doc_cache
        devices = self._devices_doc() if self.adapters else self.device_meta
        doc = build_document(s, s.events, s.samples, s.baselines, self.selected(), devices, self.state,
                             now=self.t() if self.state in CAPTURE_STATES else None,
                             extra={"template": s.template_json}, blinks=self._blinks)
        if self.state in ("review", "saved", "failed"):
            self._doc_cache = doc
        return doc

    def samples_since(self, index: int) -> tuple[int, list]:
        s = self.s
        if s is None or s.static_doc is not None:
            return 0, []
        rows = s.samples[index:]
        return len(s.samples), [[smp.feature, round(smp.t, 3), None if smp.value is None else round(smp.value, 4),
                                 smp.reasons[0] if smp.reasons else None] for smp in rows]
