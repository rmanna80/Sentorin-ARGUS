"""Audio conditioning from level blocks. Raw audio never reaches this module.

The capture side reduces the microphone to ~50 ms blocks of (rms, peak, clipped fraction,
speech-band energy ratio). From those: level in dBFS, a running noise floor, clipping,
and a heuristic voice-activity decision. Words per minute are never derived from amplitude;
see speech_metrics() for the transcription path, which needs separate opt-in and a local model.
"""
from __future__ import annotations
import math
from collections import deque
from dataclasses import dataclass
import numpy as np

DB_FLOOR = -120.0
VAD = {
    "margin_db": 10.0,        # block must exceed the noise floor by this much
    "abs_min_db": -60.0,      # and this absolute level
    "min_band_ratio": 0.35,   # share of energy in 300-3400 Hz, when the capture side provides it and no pitch number comes with it
    "min_band_ratio_with_pitch": 0.2,   # with pitch support the band rule only has to stop rumble: 0.35 rejected voiced
                                        # speech whose energy sits in its low harmonics (found on real recordings)
    "hangover_blocks": 4,     # keep 'speech' this many blocks after the last active block
    "floor_window_s": 30.0,
    "floor_percentile": 10,
    "min_pause_s": 0.25,
    # Voice-pitch support, used when the capture side sends the pitch-periodicity number. Added after real typing,
    # chewing and copy-machine noise were counted as voice (docs/VALIDATION-RECORDED-DATA.md).
    "min_pitch": 0.6,         # a block is "voiced" at or above this periodicity
    "pitch_need": 2,          # voiced blocks needed among the last `pitch_span` to confirm a voice
    "pitch_span": 4,
    "renew_pitch": 0.6,       # one block at or above this keeps a confirmed voice going
    "pitch_sustain_blocks": 6,  # a confirmed voice carries loud blocks this long past its last voiced block (unvoiced sounds)
    "backdate_blocks": 2,     # loud blocks just before the confirmation belong to the same word (leading consonant)
    "carry_s": 0.15,                # voice that began this long before a prompt was already going when it started
}
CLIP_PEAK = 0.99
MAX_CLIP_SHARE = 0.2          # share of clipped blocks above which the level is withheld


def dbfs(rms: float) -> float:
    return max(DB_FLOOR, 20.0 * math.log10(rms)) if rms > 0 else DB_FLOOR


@dataclass
class Block:
    T: float
    dur: float
    db: float
    clipped: bool
    silent: bool
    speech: bool                 # counted towards voice activity (includes the short hold after the last active block)
    loud: bool = False           # passed the level and band rules
    core: bool = False           # active itself, before any hold


class AudioProcessor:
    channel = "audio"

    def __init__(self, keep_s: float = 40.0):
        self.keep_s = keep_s
        self.blocks: deque[Block] = deque()
        self.sample_rate: float | None = None
        self._hang = 0
        self._voiced: deque[bool] = deque(maxlen=VAD["pitch_span"])
        self._since_confirmed = 10 ** 6
        self.segments: list[list[float]] = []    # voice-activity segments [T0, T1] in host time, without the hold
        self.noise_floor: float | None = None

    def clear(self):
        self.blocks.clear()
        self.segments = []
        self._hang = 0
        self._voiced.clear()
        self._since_confirmed = 10 ** 6
        self.noise_floor = None

    def feed(self, items: list[tuple]):
        """items: (T_end, duration_s, rms, peak, clip_fraction, band_ratio_or_None[, pitch_periodicity_or_None])"""
        for item in items:
            T, dur, rms, peak, clip, band = item[:6]
            pitch = item[6] if len(item) > 6 else None
            db = dbfs(rms)
            recent = [b for b in self.blocks if b.T >= T - VAD["floor_window_s"] and not b.silent]
            # The room's level is read from blocks that were not voice. Reading it from every block let a long
            # answer raise its own floor until its quieter words stopped counting (seen on real speech).
            hist = [b.db for b in recent if not b.speech] if pitch is not None else [b.db for b in recent]
            if len(hist) < 20 and self.noise_floor is None:
                hist = [b.db for b in recent]              # nothing to go on yet: start from whatever has been heard
            if len(hist) >= 20:                            # otherwise keep the last floor until enough non-voice blocks exist
                self.noise_floor = float(np.percentile(hist, VAD["floor_percentile"]))
            floor = self.noise_floor if self.noise_floor is not None else db
            need_band = VAD["min_band_ratio"] if pitch is None else VAD["min_band_ratio_with_pitch"]
            loud = db > floor + VAD["margin_db"] and db > VAD["abs_min_db"] and (band is None or band >= need_band)
            starts = T - dur
            if pitch is None:                              # no pitch information (simulator, older page): level and band only
                active = loud
            else:
                self._voiced.append(bool(loud and pitch >= VAD["min_pitch"]))
                self._since_confirmed += 1
                if sum(self._voiced) >= VAD["pitch_need"] or (loud and pitch >= VAD["renew_pitch"] and self._since_confirmed <= VAD["pitch_sustain_blocks"]):
                    self._since_confirmed = 0
                active = loud and self._since_confirmed <= VAD["pitch_sustain_blocks"]
                if active and not (self.blocks and self.blocks[-1].core):
                    for prev in list(self.blocks)[-VAD["backdate_blocks"]:][::-1]:      # the consonant that opened the word
                        if not prev.loud or prev.core or starts - prev.T > 1e-6:
                            break
                        prev.core = prev.speech = True
                        starts = prev.T - prev.dur
            if active:
                self._hang = VAD["hangover_blocks"]
            elif self._hang:
                self._hang -= 1
            speech = active or self._hang > 0
            self.blocks.append(Block(T, dur, db, peak >= CLIP_PEAK or clip > 0, rms == 0.0, speech, loud, active))
            if active:
                if self.segments and starts - self.segments[-1][1] < 0.02:
                    self.segments[-1][1] = T
                else:
                    self.segments.append([starts, T])
        while self.blocks and self.blocks[0].T < (self.blocks[-1].T - self.keep_s):
            self.blocks.popleft()

    def compute(self, T: float, window_s: float = 1.0) -> dict:
        t0 = T - window_s
        win = [b for b in self.blocks if t0 < b.T <= T + 1e-9]
        covered = sum(b.dur for b in win)
        def both(v, q, r):
            return {"audio_level": (v[0], q, r, t0, T), "speech_fraction": (v[1], q, r, t0, T)}
        if covered < 0.5 * window_s:
            return both((None, None), 0.0, ("stale",) if self.blocks else ("no_device",))
        if all(b.silent for b in win):
            return both((None, None), 0.0, ("audio_silent",))
        clip_share = sum(b.clipped for b in win) / len(win)
        if clip_share > MAX_CLIP_SHARE:
            return both((None, None), 0.0, ("audio_clipping",))
        level = float(np.mean([b.db for b in win]))
        frac = sum(b.dur for b in win if b.speech) / covered
        q = round(min(1.0, covered / window_s) * (1.0 - clip_share), 3)
        return both((level, frac), q, ())

    def speech_stats(self, T0: float, T1: float, excluded: list[tuple[float, float]] = (),
                     operator: list[tuple[float, float]] = ()) -> dict:
        """Voice-activity summary for one prompt window (host times).

        `excluded` are pauses. `operator` are stretches the operator marked as their own voice: they are
        removed too, and reported. Voice that was already going when the prompt began is not an onset."""
        raw = [(a, b) for a, b in self.segments if b > T0 and a < T1]
        segs = [[max(a, T0), min(b, T1)] for a, b in raw]
        op = sorted((max(a, T0), min(b, T1)) for a, b in operator if b > T0 and a < T1)
        for p0, p1 in list(excluded) + op:
            segs = [s for a, b in segs for s in ([[a, min(b, p0)]] if a < p0 else []) + ([[max(a, p1), b]] if b > p1 else [])
                    if s[1] > s[0]]
        merged: list[list[float]] = []
        for a, b in segs:
            if merged and a - merged[-1][1] < VAD["min_pause_s"]:
                merged[-1][1] = b
            else:
                merged.append([a, b])
        pauses = [merged[i + 1][0] - merged[i][1] for i in range(len(merged) - 1)]
        carried = bool(merged) and merged[0][0] - T0 < 1e-6 and any(a < T0 - VAD["carry_s"] for a, _ in raw)
        before = [b for _, b in op if merged and b <= merged[0][0] + VAD["min_pause_s"]]
        return {
            "speech_time_s": round(sum(b - a for a, b in merged), 3),
            "voice_onset_latency_s": round(merged[0][0] - T0, 3) if merged and not carried else None,
            "voice_at_prompt_start": carried,
            "pause_count": len(pauses),
            "mean_pause_s": round(float(np.mean(pauses)), 3) if pauses else None,
            "segments": [[round(a - T0, 3), round(b - T0, 3)] for a, b in merged],
            "operator_voice_s": round(sum(b - a for a, b in op), 3),
            "operator_voice": [[round(a - T0, 3), round(b - T0, 3)] for a, b in op],
            "latency_after_operator_s": round(max(0.0, merged[0][0] - max(before)), 3) if before else None,
            "method": "voice-activity heuristic; not word-level",
        }


# --------------------------------------------------------------------------------------
# Transcription-derived metrics. Pure functions over word timestamps so they are testable
# without a model. The engine only calls these when a local transcriber is installed and
# the participant separately opted in; otherwise speaking_rate stays unavailable.
# --------------------------------------------------------------------------------------
DEFAULT_FILLERS = ("um", "uh", "er", "erm", "hmm")     # explicit, language-specific (English) list


def speech_metrics(words: list[dict], prompt_onset_s: float, min_pause_s: float = 0.25,
                   fillers: tuple[str, ...] = DEFAULT_FILLERS) -> dict:
    """words: [{'w': str, 't0': s, 't1': s, 'p': probability?}] for the participant only."""
    words = sorted((w for w in words if w["t1"] > w["t0"]), key=lambda w: w["t0"])
    if not words:
        return {"word_count": 0, "speaking_rate_wpm": None, "articulation_rate_wpm": None,
                "response_latency_s": None, "pause_count": 0, "mean_pause_s": None, "filler_count": 0,
                "mean_word_probability": None}
    span = words[-1]["t1"] - words[0]["t0"]
    gaps = [b["t0"] - a["t1"] for a, b in zip(words, words[1:])]
    pauses = [g for g in gaps if g >= min_pause_s]
    voiced = span - sum(pauses)
    norm = [w["w"].strip().lower().strip(".,!?;:\"'") for w in words]
    probs = [w["p"] for w in words if w.get("p") is not None]
    return {
        "word_count": len(words),
        "speaking_rate_wpm": round(60 * len(words) / span, 1) if span >= 1.0 else None,
        "articulation_rate_wpm": round(60 * len(words) / voiced, 1) if voiced >= 1.0 else None,
        "response_latency_s": round(words[0]["t0"] - prompt_onset_s, 3),
        "pause_count": len(pauses),
        "mean_pause_s": round(float(np.mean(pauses)), 3) if pauses else None,
        "filler_count": sum(n in fillers for n in norm),
        "mean_word_probability": round(float(np.mean(probs)), 3) if probs else None,
    }


def transcriber_status() -> dict:
    """Reports whether an optional local engine is importable. Never downloads anything."""
    try:
        import faster_whisper  # noqa: F401
        return {"available": True, "engine": "faster-whisper", "verified": False,
                "note": "Engine importable; no model has been verified in this build."}
    except Exception:
        return {"available": False, "engine": None, "verified": False, "reason": "model_missing",
                "note": "No local speech engine installed. Level and voice-activity features still work."}
