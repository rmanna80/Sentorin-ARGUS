"""Quality-aware combination of same-target estimates, with abstention. DISABLED in the product.

S = Σ(wᵢ·sᵢ) over modalities that estimate the SAME precisely defined target over
compatible windows (for example participant-reported task effort, trained on explicitly
collected ratings). Weights are non-negative and sum to one after invalid inputs are
removed. The function abstains instead of guessing.

No target has been validated: there is no labelled data and no trained model in this
repository, so `REGISTRY` is empty and nothing in the app calls combine() on session data.
There is deliberately no target for truthfulness, deception, concealment, guilt or intent,
and `define_target` refuses to register one. A weighted average is not a calibrated
probability and is never presented as one.
"""
from __future__ import annotations
from dataclasses import dataclass, field

FORBIDDEN_TARGETS = ("truth", "lie", "lying", "decept", "conceal", "guilt", "intent", "suspicio", "honest", "credib",
                     # facial movement is reported as movement: no target may name what a person feels
                     "emotion", "mood", "anger", "angry", "fear", "afraid", "happ", "sadness", "disgust", "surprise",
                     "contempt", "nervous", "anxi")
REGISTRY: dict[str, "Target"] = {}
QUALITY_STATES = ("Ready", "Limited", "Recalibrate", "Unavailable")


@dataclass(frozen=True)
class Target:
    id: str
    label: str                       # what the number means, in the participant's terms
    unit: str
    validated_combinations: frozenset   # frozenset of frozensets of modality names
    model_version: str
    min_coverage: float = 0.5


@dataclass
class Estimate:
    modality: str
    value: float | None
    sqi: float                       # 0..1 signal reliability for this window
    coverage: float                  # usable share of the window
    calibrated: bool = True          # personal baseline available
    target: str = ""
    window: tuple[float, float] = (0.0, 0.0)


@dataclass
class FusionResult:
    value: float | None
    abstained: bool
    reason: str | None
    weights: dict = field(default_factory=dict)
    excluded: dict = field(default_factory=dict)
    eligible: list = field(default_factory=list)
    model_version: str | None = None
    calibrated_probability: bool = False     # never True without a tested calibration

    def log(self) -> dict:
        return {"model_version": self.model_version, "eligible": self.eligible, "exclusions": self.excluded,
                "weights": self.weights, "abstained": self.abstained, "abstention_reason": self.reason, "value": self.value}


def define_target(target: Target):
    name = f"{target.id} {target.label}".lower()
    if any(bad in name for bad in FORBIDDEN_TARGETS):
        raise ValueError("ARGUS does not estimate truthfulness, concealment, guilt, intent or emotion.")
    REGISTRY[target.id] = target


def combine(target: Target, estimates: list[Estimate], weighting: str = "sqi") -> FusionResult:
    """weighting: 'equal' or 'sqi'. Abstains on a mismatched target/window, missing coverage or
    calibration, or a modality combination that was never validated."""
    excluded, ok = {}, []
    windows = {e.window for e in estimates}
    if len(windows) > 1:
        return FusionResult(None, True, "incompatible_windows", model_version=target.model_version)
    for e in estimates:
        if e.target != target.id:
            excluded[e.modality] = "different_target"
        elif e.value is None:
            excluded[e.modality] = "unavailable"
        elif e.coverage < target.min_coverage:
            excluded[e.modality] = "insufficient_coverage"
        elif not e.calibrated:
            excluded[e.modality] = "not_calibrated"
        elif e.sqi <= 0:
            excluded[e.modality] = "zero_quality"
        else:
            ok.append(e)
    names = frozenset(e.modality for e in ok)
    res = FusionResult(None, True, None, excluded=excluded, eligible=sorted(names), model_version=target.model_version)
    if not ok:
        res.reason = "insufficient_signal"
        return res
    if names not in target.validated_combinations:
        res.reason = "combination_not_validated"
        return res
    raw = {e.modality: (1.0 if weighting == "equal" else e.sqi) for e in ok}
    total = sum(raw.values())
    res.weights = {k: v / total for k, v in raw.items()}
    res.value = sum(res.weights[e.modality] * e.value for e in ok)
    res.abstained = False
    return res
