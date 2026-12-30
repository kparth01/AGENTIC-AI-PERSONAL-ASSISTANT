"""Model-aware context management.

Every request is sized from the active model's context window (see model_registry):

  input budget = min(context_window - max_output, CONTEXT_MAX_INPUT_TOKENS) * 0.9
    - system prompt + tool definitions          (fixed)
    - permanent memories                        (~10%, capped)
    - working space for this turn's tool loop   (~35%)
    - conversation history                      (the rest)

When the history no longer fits, the oldest turns are folded into a rolling summary
(written by the small model) instead of being dropped. Tool results are cut to a size
that scales with the budget, so a 32k local model and a 1M Claude model both stay safe.

Token counts are estimated locally from characters and corrected with the real
input token counts the API reports after each call.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Awaitable, Callable

from .model_registry import ModelSpec

SAFETY = 0.9


@dataclass
class Budget:
    total_input: int
    fixed: int
    memory: int
    turn_workspace: int
    history: int
    tool_result_max: int


class ContextManager:
    def __init__(self, spec: ModelSpec, ceiling: int):
        self.spec = spec
        self.ceiling = ceiling
        self.calibration = 1.0

    # ---- token estimates -------------------------------------------------
    def estimate(self, value) -> int:
        if value is None:
            return 0
        if not isinstance(value, str):
            value = json.dumps(value, default=str)
        return math.ceil(len(value) / self.spec.chars_per_token * self.calibration) + 4

    def estimate_messages(self, messages: list[dict]) -> int:
        total = 0
        for m in messages:
            total += self.estimate(m.get("content") or "")
            for tc in m.get("tool_calls") or []:
                total += self.estimate(tc.arguments) + 10
            total += 1_600 * len(m.get("images") or [])  # a screenshot costs ~1.6k tokens
        return total

    def observe(self, estimated: int, actual: int) -> None:
        """Nudge the chars-per-token estimate toward what the API actually counted."""
        if estimated <= 0 or actual <= 0:
            return
        ratio = actual / estimated
        self.calibration = min(2.0, max(0.5, self.calibration * (0.7 + 0.3 * ratio)))

    # ---- budgets ---------------------------------------------------------
    def budget(self, system: str, tools: list[dict]) -> Budget:
        window_input = self.spec.context_window - self.spec.max_output
        total = int(min(window_input, self.ceiling) * SAFETY)
        fixed = self.estimate(system) + self.estimate(tools)
        remaining = max(total - fixed, 2_000)
        memory = int(min(remaining * 0.10, 4_000))
        turn = int(remaining * 0.35)
        history = remaining - memory - turn
        tool_result_max = int(min(max(remaining * 0.08, 800), 10_000))
        return Budget(total, fixed, memory, turn, history, tool_result_max)

    # ---- tool results ----------------------------------------------------
    def clip_tool_result(self, text: str, budget: Budget) -> str:
        max_chars = int(budget.tool_result_max * self.spec.chars_per_token)
        if len(text) <= max_chars:
            return text
        head = text[: int(max_chars * 0.8)]
        tail = text[-int(max_chars * 0.15):]
        return f"{head}\n\n[... {len(text) - len(head) - len(tail)} characters cut to fit the context ...]\n\n{tail}"

    # ---- history ---------------------------------------------------------
    async def fit_history(
        self,
        transcript: list[dict],
        summary: str,
        summarized_upto: int,
        budget: Budget,
        summarize: Callable[[str, list[dict], int], Awaitable[str]],
        min_recent: int = 4,
    ) -> tuple[list[dict], str, int]:
        """Return (recent messages to send, summary, new summarized_upto).

        Folds the oldest unsummarized messages into the summary until the rest fit.
        """
        recent = transcript[summarized_upto:]
        summary_cap = max(300, int(budget.history * 0.25))

        def size() -> int:
            return self.estimate_messages(recent) + self.estimate(summary)

        if size() <= budget.history:
            return recent, summary, summarized_upto

        fold: list[dict] = []
        while size() > budget.history and len(recent) > min_recent:
            # Fold a user/assistant pair at a time so the history never starts mid-exchange.
            fold.extend(recent[:2])
            recent = recent[2:]
        if fold:
            summary = await summarize(summary, fold, summary_cap)
            summarized_upto += len(fold)
        # Still too large (a few huge messages): cut their text, keep the newest intact.
        while size() > budget.history and len(recent) > 1:
            biggest = max(range(len(recent) - 1), key=lambda i: len(recent[i].get("content") or ""))
            content = recent[biggest].get("content") or ""
            if len(content) < 400:
                break
            recent[biggest] = {**recent[biggest], "content": content[: len(content) // 2] + " [...]"}
        return recent, summary, summarized_upto
