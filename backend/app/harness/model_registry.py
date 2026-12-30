"""What each model can hold. The context manager sizes every request from these numbers."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    name: str
    context_window: int      # tokens the model accepts as input + output
    max_output: int          # most output tokens we ask for per call
    chars_per_token: float   # rough ratio for local estimates before the API reports real usage
    vision: bool = True


# Families are matched by prefix so dated or tagged variants (qwen3.5:4b-q4) still resolve.
_SPECS: list[ModelSpec] = [
    ModelSpec("claude-fable-5", 1_000_000, 16_000, 3.5),
    ModelSpec("claude-mythos-5", 1_000_000, 16_000, 3.5),
    ModelSpec("claude-opus-5", 1_000_000, 16_000, 3.5),
    ModelSpec("claude-opus-4", 1_000_000, 16_000, 3.5),
    ModelSpec("claude-sonnet-5", 1_000_000, 16_000, 3.5),
    ModelSpec("claude-sonnet-4", 1_000_000, 16_000, 3.5),
    ModelSpec("claude-haiku-5", 1_000_000, 8_000, 3.5),
    ModelSpec("claude-haiku-4", 200_000, 8_000, 3.5),
    ModelSpec("gpt-4.1", 1_000_000, 8_000, 4.0),
    ModelSpec("gpt-5", 400_000, 8_000, 4.0),
    ModelSpec("gpt-4o", 128_000, 4_096, 4.0),
    ModelSpec("o4-mini", 200_000, 8_000, 4.0),
    ModelSpec("qwen3.5", 32_768, 2_048, 3.2, vision=False),
    ModelSpec("qwen2.5", 32_768, 2_048, 3.2, vision=False),
    ModelSpec("gemma", 32_768, 2_048, 3.2, vision=False),
    ModelSpec("llama", 8_192, 1_024, 3.2, vision=False),
]

DEFAULT_SPEC = ModelSpec("unknown", 32_768, 2_048, 3.5, vision=False)


def get_spec(model: str) -> ModelSpec:
    name = model.lower()
    best: ModelSpec | None = None
    for spec in _SPECS:
        if name.startswith(spec.name) and (best is None or len(spec.name) > len(best.name)):
            best = spec
    if best is None:
        return ModelSpec(model, DEFAULT_SPEC.context_window, DEFAULT_SPEC.max_output,
                         DEFAULT_SPEC.chars_per_token, DEFAULT_SPEC.vision)
    return ModelSpec(model, best.context_window, best.max_output, best.chars_per_token, best.vision)
