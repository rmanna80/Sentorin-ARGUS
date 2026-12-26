"""Feature registry: one definition per measurement, shared by every stage."""
from __future__ import annotations
from dataclasses import dataclass, asdict

HOP_S = 0.5  # every feature is emitted on one shared 0.5 s grid


@dataclass(frozen=True)
class FeatureSpec:
    id: str
    label: str
    unit: str
    channel: str            # pulse | camera | audio
    window_s: float         # analysis window ending at the sample time
    precision: int
    algorithm: str
    # baseline requirements (feature-specific; see docs/ALGORITHMS.md)
    base_min_valid_s: float = 20.0
    base_min_samples: int = 5
    base_min_coverage: float = 0.5
    base_max_spread: float | None = None   # max robust spread (1.4826*MAD) in feature units
    drift_limit: float | None = None       # recovery drift flag threshold in feature units
    enabled: bool = True
    disabled_reason: str | None = None
    legacy_key: str | None = None          # v0.1 column name

    def public(self) -> dict:
        d = asdict(self)
        d["hop_s"] = HOP_S
        return d


_F = FeatureSpec
FEATURES: dict[str, FeatureSpec] = {f.id: f for f in [
    _F("pulse_rate", "Pulse rate", "bpm", "pulse", 5.0, 1, "autocorr-v2 (IR, detrended, parabolic peak)",
       base_max_spread=12.0, drift_limit=6.0, legacy_key="hr"),
    _F("motion_rms", "Hand motion", "g", "pulse", 1.0, 3, "accelerometer RMS about window mean",
       base_max_spread=None, drift_limit=None),
    _F("eye_opening", "Eye opening", "ratio", "camera", 1.0, 3, "FaceMesh (attention model) lid gap / eye width, mean of both eyes",
       base_max_spread=0.12, drift_limit=0.05, legacy_key="eye"),
    _F("mouth_opening", "Mouth opening", "ratio", "camera", 1.0, 3, "FaceMesh (attention model) inner-lip gap / mouth width (geometry only)",
       base_max_spread=0.25, drift_limit=0.05, legacy_key="mouth"),
    _F("blink_rate", "Blink rate", "/min", "camera", 10.0, 1, "adaptive-threshold closures 60-500 ms, 10 s window",
       base_max_spread=None, drift_limit=None),
    _F("head_yaw", "Head yaw", "deg", "camera", 1.0, 1,
       "direction the face points, from the mesh's 3D eye-corner and forehead-chin axes; + = towards image right"),
    _F("head_pitch", "Head pitch", "deg", "camera", 1.0, 1,
       "direction the face points, from the mesh's 3D eye-corner and forehead-chin axes; + = tipped up; neutral is not zero"),
    # ---- facial movement: that part of the face moved, never why. No emotion or intent label exists anywhere above these.
    _F("brow_height", "Brow height", "ratio", "camera", 1.0, 3,
       "brow midpoint to eye-corner midpoint / outer-eye-corner distance, 3D landmarks, mean of both sides", base_max_spread=0.05),
    _F("mouth_width", "Mouth width", "ratio", "camera", 1.0, 3,
       "lip corner to lip corner / outer-eye-corner distance, 3D landmarks", base_max_spread=0.10),
    _F("lip_height", "Visible lip height", "ratio", "camera", 1.0, 3,
       "upper + lower lip, outer edge to inner edge / outer-eye-corner distance, 3D landmarks", base_max_spread=0.06),
    _F("jaw_drop", "Jaw drop", "ratio", "camera", 1.0, 3,
       "nose base to chin / outer-eye-corner distance, 3D landmarks", base_max_spread=0.10),
    _F("gaze_h", "Gaze, horizontal", "ratio", "camera", 1.0, 3,
       "iris centre position between the eye corners, 0 = centred, + = towards image right, mean of both eyes; not a point of regard",
       base_max_spread=0.12),
    _F("gaze_v", "Gaze, vertical", "ratio", "camera", 1.0, 3,
       "iris centre offset from the eye-corner line / eye width, + = down, mean of both eyes; not a point of regard",
       base_max_spread=0.10),
    _F("head_motion", "Head movement", "deg", "camera", 1.0, 2,
       "combined spread (SD) of head yaw, pitch and roll inside the window"),
    _F("audio_level", "Sound level", "dBFS", "audio", 1.0, 1, "mean of 50 ms block RMS levels",
       base_max_spread=15.0, drift_limit=6.0, legacy_key="audio"),
    _F("speech_fraction", "Voice activity", "ratio", "audio", 1.0, 2, "energy + speech-band heuristic VAD (unvalidated)",
       base_max_spread=None, drift_limit=None),
    # ---- gated: implemented as functions with fixture tests, not shown as measurements ----
    _F("prv_rmssd", "PRV RMSSD", "ms", "pulse", 60.0, 1, "inter-pulse intervals from PPG peaks",
       enabled=False, disabled_reason="not_validated"),
    _F("prv_sdnn", "PRV SDNN", "ms", "pulse", 60.0, 1, "inter-pulse intervals from PPG peaks",
       enabled=False, disabled_reason="not_validated"),
    _F("prv_pnn50", "PRV pNN50", "%", "pulse", 60.0, 1, "inter-pulse intervals from PPG peaks",
       enabled=False, disabled_reason="not_validated"),
    _F("spo2", "SpO₂", "%", "pulse", 5.0, 0, "ratio-of-ratios (not implemented)",
       enabled=False, disabled_reason="spo2_requirements"),
    _F("speaking_rate", "Speaking rate", "wpm", "audio", 10.0, 0, "word timestamps from local transcription",
       enabled=False, disabled_reason="transcription_disabled"),
]}

ENABLED = [f for f in FEATURES.values() if f.enabled]
CHANNELS = ("pulse", "camera", "audio")
CHANNEL_LABELS = {"pulse": "Pulse + motion", "camera": "Camera", "audio": "Microphone"}
LEGACY_KEYS = {f.legacy_key: f.id for f in FEATURES.values() if f.legacy_key}


def by_channel(channel: str) -> list[FeatureSpec]:
    return [f for f in ENABLED if f.channel == channel]
