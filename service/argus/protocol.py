"""Data-driven session templates: schema, validation, built-ins and seeded resolution.

A template is plain data. Imported templates are validated against a strict schema:
unknown fields, markup, control characters, backward jumps and oversized content are
rejected. Branches may only go forward, so a session always terminates.
"""
from __future__ import annotations
import json
import random
import re
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from . import TEMPLATE_SCHEMA_VERSION

ID_RE = r"^[a-z0-9][a-z0-9_-]{0,39}$"
StepType = Literal["quiet_baseline", "speaking_baseline", "memory_cue", "arithmetic", "recognition", "item_series", "question",
                   "challenge", "effort_rating", "familiarity_rating", "prompt", "recovery"]
BASELINE_REFERENCE = {"quiet_baseline": "quiet_rest", "speaking_baseline": "neutral_speech"}
STATE_FOR = {"quiet_baseline": "quiet_baseline", "speaking_baseline": "speaking_baseline", "recovery": "recovery"}
TASK_TYPES = {"arithmetic", "recognition", "question", "challenge", "effort_rating", "familiarity_rating"}
_MARKUP = re.compile(r"<\s*/?\s*[a-zA-Z!]|javascript:|data:text/html", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
DEFAULT_WORDS = ["Harbor", "Willow", "Meadow", "Copper", "Lantern", "Pebble", "Saddle", "Orchard"]


def _clean(v: str) -> str:
    if _CONTROL.search(v) or _MARKUP.search(v):
        raise ValueError("text may not contain markup, script or control characters")
    return v.strip()


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Generator(_Strict):
    kind: Literal["cue", "arithmetic", "recognition", "series"]
    pool: list[str] | None = Field(default=None, min_length=4, max_length=24)
    cue: str | None = Field(default=None, pattern=ID_RE)      # recognition: id of the memory_cue step
    alternatives: int = Field(default=4, ge=3, le=5)           # recognition: plausible matched alternatives

    @field_validator("pool")
    @classmethod
    def _pool(cls, v):
        if v is None:
            return v
        v = [_clean(x) for x in v]
        if any(not 1 <= len(x) <= 40 for x in v) or len(set(v)) != len(v):
            raise ValueError("pool items must be unique and 1-40 characters")
        return v


class Transition(_Strict):
    on: Literal["correct", "incorrect", "no_response", "skipped", "answer"]
    equals: str | None = Field(default=None, max_length=60)
    goto: str = Field(pattern=ID_RE)


class Step(_Strict):
    id: str = Field(pattern=ID_RE)
    type: StepType
    name: str = Field(min_length=1, max_length=60)
    prompt: str = Field(default="", max_length=400)
    guide: str = Field(default="", max_length=400)
    duration_s: float = Field(ge=1, le=1800)
    spoken: bool = False
    comparison_baseline: Literal["quiet_rest", "neutral_speech"] | None = None
    options: list[str] | None = Field(default=None, min_length=2, max_length=8)
    correct: str | None = Field(default=None, max_length=60)
    randomize_options: bool = False
    generator: Generator | None = None
    markers: list[str] = Field(default_factory=list, max_length=8)
    transitions: list[Transition] = Field(default_factory=list, max_length=6)

    @field_validator("duration_s", mode="before")
    @classmethod
    def _num(cls, v):
        return float(v) if isinstance(v, int) and not isinstance(v, bool) else v

    @field_validator("name", "prompt", "guide", "correct")
    @classmethod
    def _text(cls, v):
        return v if v is None else _clean(v)

    @field_validator("options", "markers")
    @classmethod
    def _items(cls, v):
        if v is None:
            return v
        v = [_clean(x) for x in v]
        if any(not 1 <= len(x) <= 60 for x in v):
            raise ValueError("items must be 1-60 characters")
        return v

    @model_validator(mode="after")
    def _consistent(self):
        if self.options and len(set(self.options)) != len(self.options):
            raise ValueError(f"step {self.id}: options must be unique")
        if self.correct is not None and self.options and self.correct not in self.options:
            raise ValueError(f"step {self.id}: correct answer is not one of the options")
        g = self.generator
        if g:
            want = {"cue": "memory_cue", "arithmetic": "arithmetic", "recognition": "recognition", "series": "item_series"}[g.kind]
            if self.type != want:
                raise ValueError(f"step {self.id}: generator '{g.kind}' requires step type '{want}'")
            if g.kind in ("recognition", "series") and not g.cue:
                raise ValueError(f"step {self.id}: {g.kind} generator needs the id of its memory_cue step")
            if g.kind == "series" and (self.transitions or self.options):
                raise ValueError(f"step {self.id}: an item series has no options or branches")
        elif self.type == "item_series":
            raise ValueError(f"step {self.id}: type 'item_series' needs a series generator")
        elif self.type in ("arithmetic", "recognition", "effort_rating", "familiarity_rating") and not self.options:
            raise ValueError(f"step {self.id}: type '{self.type}' needs options or a generator")
        return self

    @property
    def baseline(self) -> str:
        return self.comparison_baseline or ("neutral_speech" if self.spoken else "quiet_rest")


class Template(_Strict):
    schema_: Literal["argus.template"] = Field(alias="schema")
    version: Literal[1]
    id: str = Field(pattern=ID_RE)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=400)
    inputs: list[Literal["camera", "audio", "pulse"]] = Field(default_factory=lambda: ["camera", "audio", "pulse"])
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    steps: list[Step] = Field(min_length=1, max_length=60)

    @field_validator("name", "description")
    @classmethod
    def _text(cls, v):
        return _clean(v)

    @model_validator(mode="after")
    def _graph(self):
        ids = [s.id for s in self.steps]
        if len(set(ids)) != len(ids):
            raise ValueError("step ids must be unique")
        index = {s: i for i, s in enumerate(ids)}
        for i, s in enumerate(self.steps):
            for tr in s.transitions:
                if tr.goto not in index:
                    raise ValueError(f"step {s.id}: transition target '{tr.goto}' does not exist")
                if index[tr.goto] <= i:
                    raise ValueError(f"step {s.id}: transitions may only jump forward (to '{tr.goto}' would loop)")
            g = s.generator
            if g and g.kind in ("recognition", "series"):
                if g.cue not in index or index[g.cue] >= i or self.steps[index[g.cue]].type != "memory_cue":
                    raise ValueError(f"step {s.id}: cue '{g.cue}' must be an earlier memory_cue step")
        if self.total_s() > 7200:
            raise ValueError("total duration exceeds two hours")
        return self

    def total_s(self) -> float:
        """An item series shows its cue word and each alternative for `duration_s` apiece."""
        return sum(s.duration_s * ((s.generator.alternatives + 1) if s.type == "item_series" else 1) for s in self.steps)

    def summary(self) -> dict:
        from .review import short_prompts                  # here, not at the top: review does not need protocols
        return {"short_prompts": short_prompts([{"name": s.name, "duration_s": s.duration_s} for s in self.steps], self.inputs),
                "id": self.id, "name": self.name, "description": self.description, "version": self.version,
                "steps": len(self.steps), "estimated_duration_s": round(self.total_s(), 1),
                "inputs": self.inputs,
                "branching": [f"{s.name}: on {t.on}{' = ' + t.equals if t.equals else ''} → {t.goto}"
                              for s in self.steps for t in s.transitions],
                "has_quiet_baseline": any(s.type == "quiet_baseline" for s in self.steps),
                "has_speaking_baseline": any(s.type == "speaking_baseline" for s in self.steps)}

    def to_json(self) -> dict:
        return json.loads(self.model_dump_json(by_alias=True, exclude_none=True))


def validate_template(data) -> Template:
    """Raises ValueError with a readable message on any problem."""
    if not isinstance(data, dict):
        raise ValueError("a template must be a JSON object")
    if len(json.dumps(data)) > 200_000:
        raise ValueError("template is too large")
    try:
        return Template.model_validate(data)
    except Exception as exc:
        errs = getattr(exc, "errors", None)
        if errs:
            msg = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'template'}: {e['msg']}" for e in errs()[:6])
            raise ValueError(msg) from None
        raise ValueError(str(exc)) from None


# --------------------------------------------------------------------------------------
# Built-in templates
# --------------------------------------------------------------------------------------
def _standard(tid: str, name: str, desc: str, d: tuple, extra: list | None = None) -> dict:
    read = "“The path around the lake passes a wooden bench and a row of tall trees.”"
    steps = [
        {"id": "quiet", "type": "quiet_baseline", "name": "Quiet baseline", "prompt": "Rest quietly",
         "guide": "Sit comfortably and keep your head and hand still.", "duration_s": d[0]},
        {"id": "speech", "type": "speaking_baseline", "name": "Neutral speech", "prompt": "Read this aloud",
         "guide": read, "duration_s": d[1], "spoken": True},
        {"id": "cue", "type": "memory_cue", "name": "Memory cue", "guide": "Remember this word. It will disappear in a moment.",
         "duration_s": d[2], "generator": {"kind": "cue"}},
        {"id": "sum", "type": "arithmetic", "name": "Timed arithmetic", "guide": "Select your answer before the timer ends.",
         "duration_s": d[3], "generator": {"kind": "arithmetic"}, "markers": ["task"]},
        {"id": "recall", "type": "recognition", "name": "Recognition", "prompt": "Which word did you see?",
         "guide": "Select the word you were asked to remember.", "duration_s": d[4],
         "generator": {"kind": "recognition", "cue": "cue", "alternatives": 4}, "markers": ["task"]},
        *(extra or []),
        {"id": "recovery", "type": "recovery", "name": "Recovery", "prompt": "Return to rest",
         "guide": "Relax and stay quiet until the timer ends.", "duration_s": d[5]},
    ]
    return {"schema": "argus.template", "version": TEMPLATE_SCHEMA_VERSION, "id": tid, "name": name,
            "description": desc, "steps": steps}


_EFFORT = {"id": "effort", "type": "effort_rating", "name": "Effort rating", "prompt": "How much effort did the tasks take?",
           "guide": "1 = very little, 7 = a great deal. This is your own rating.", "duration_s": 12.0,
           "options": ["1", "2", "3", "4", "5", "6", "7"]}
BUILTINS: dict[str, dict] = {
    "demo-short": _standard("demo-short", "Short demo", "About 35 seconds. Simulated signals; your answers and timing are real.",
                            (6.0, 6.0, 3.0, 7.0, 7.0, 6.0)),
    "standard": _standard("standard", "Standard session", "Quiet rest, neutral speech, memory cue, arithmetic, recognition and recovery.",
                          (60.0, 15.0, 5.0, 15.0, 15.0, 20.0)),
    "practice": _standard("practice", "Practice", "A shorter run with an effort rating, for getting used to the flow.",
                          (30.0, 10.0, 5.0, 12.0, 12.0, 15.0), [_EFFORT]),
}


class TemplateStore:
    """Built-in templates are read-only. User templates are JSON files named by their validated id."""
    def __init__(self, folder: Path | None):
        self.folder = folder
        if folder:
            folder.mkdir(parents=True, exist_ok=True)

    def _path(self, tid: str) -> Path:
        if not re.match(ID_RE, tid):
            raise ValueError("invalid template id")
        return self.folder / f"{tid}.json"

    def list(self) -> list[dict]:
        out = [{**validate_template(t).summary(), "builtin": True} for t in BUILTINS.values()]
        if self.folder:
            for f in sorted(self.folder.glob("*.json")):
                try:
                    out.append({**validate_template(json.loads(f.read_text("utf-8"))).summary(), "builtin": False})
                except Exception as exc:
                    out.append({"id": f.stem, "name": f.stem, "builtin": False, "invalid": str(exc)[:200]})
        return out

    def get(self, tid: str) -> Template:
        if tid in BUILTINS:
            return validate_template(BUILTINS[tid])
        if not self.folder or not self._path(tid).exists():
            raise KeyError(tid)
        return validate_template(json.loads(self._path(tid).read_text("utf-8")))

    def save(self, data: dict) -> Template:
        t = validate_template(data)
        if t.id in BUILTINS:
            raise ValueError("built-in templates are read-only; duplicate it under a new id")
        if not self.folder:
            raise ValueError("template storage is unavailable")
        self._path(t.id).write_text(json.dumps(t.to_json(), indent=2, ensure_ascii=False), "utf-8")
        return t

    def delete(self, tid: str):
        if tid in BUILTINS:
            raise ValueError("built-in templates cannot be deleted")
        p = self._path(tid)
        if p.exists():
            p.unlink()


# --------------------------------------------------------------------------------------
# Resolution: turn a template into the concrete steps shown in one session.
# --------------------------------------------------------------------------------------
def resolve(template: Template, seed: int) -> list[dict]:
    """Seeded, reproducible. Returns step dicts with displayed options and answers filled in."""
    rng = random.Random(seed)
    cues: dict[str, tuple[str, list[str]]] = {}
    out, block = [], 0
    for s in template.steps:
        d = {"id": s.id, "type": s.type, "name": s.name, "prompt": s.prompt, "guide": s.guide,
             "duration_s": float(s.duration_s), "spoken": s.spoken, "comparison_baseline": s.baseline,
             "options": list(s.options) if s.options else None, "correct": s.correct, "markers": list(s.markers),
             "transitions": [t.model_dump() for t in s.transitions], "generated": None}
        g = s.generator
        if g and g.kind == "cue":
            pool = g.pool or DEFAULT_WORDS
            target = rng.choice(pool)
            cues[s.id] = (target, list(pool))
            d["prompt"] = target
            d["generated"] = {"kind": "cue", "target": target}
        elif g and g.kind == "arithmetic":
            a, b = rng.randint(12, 23), rng.randint(4, 9)
            n = a + b
            opts = [str(n - 2), str(n - 1), str(n), str(n + 1)]
            rng.shuffle(opts)
            d.update(prompt=f"{a} + {b} = ?", options=opts, correct=str(n))
            d["generated"] = {"kind": "arithmetic", "a": a, "b": b}
        elif g and g.kind == "recognition":
            target, pool = cues[g.cue]
            others = [w for w in pool if w != target]
            rng.shuffle(others)
            opts = others[:g.alternatives]
            # counterbalance: the target's position rotates across repeated recognition blocks
            pos = (rng.randrange(g.alternatives + 1) if block == 0 else (out_pos + 1) % (g.alternatives + 1))
            out_pos = pos
            opts.insert(pos, target)
            block += 1
            d.update(options=opts, correct=target)
            d["generated"] = {"kind": "recognition", "cue": g.cue, "target_position": pos, "block": block}
        elif g and g.kind == "series":
            # each item is its own timed prompt, so each has an exact onset and its own measurements
            target, pool = cues[g.cue]
            others = [w for w in pool if w != target]
            rng.shuffle(others)
            items = others[:g.alternatives]
            pos = (rng.randrange(g.alternatives + 1) if block == 0 else (out_pos + 1) % (g.alternatives + 1))
            out_pos = pos
            items.insert(pos, target)
            block += 1
            for k, word in enumerate(items):
                out.append({**d, "id": f"{s.id}-{k + 1}", "type": "item", "name": f"{s.name} {k + 1}/{len(items)}", "prompt": word,
                            "options": None, "correct": None, "transitions": [],
                            "generated": {"kind": "series_item", "series": s.id, "cue": g.cue, "position": k, "item": word,
                                          "was_shown": word == target}})
            continue
        elif s.randomize_options and d["options"]:
            rng.shuffle(d["options"])
        out.append(d)
    return out
