"""Comparing two prompt versions on the same golden set.

The thing this exists to prevent is a prompt change being sold on one number. A new
prompt that raises the pass rate two points while tripling the output tokens is a
tradeoff, and a report that shows only the two points is not a summary of it — it is an
argument for it, made by omission. So :meth:`PromptDiff.report` always prints quality
and cost together and never combines them, because there is no exchange rate between
"three points of pass rate" and "40% more tokens" that is not somebody's opinion
wearing a number's clothes.

The second thing it prevents is the one phase 3 established. Nine of forty-five cases
in this suite give different verdicts on identical input, so a case that moved between
two prompt versions has two candidate explanations — the prompt, or the coin. The same
`not_attributable` rule applies here and matters more: a prompt comparison is exactly
the moment someone wants to believe their change worked.

## What "cost" means on a local model

``cost_usd`` is provider billing, so it is zero here and will stay zero until a hosted
adapter exists. That is honest about the invoice and useless as a comparison, which is
why the report leads with **tokens** and **latency**. Tokens are the portable signal:
they are what a hosted provider bills for, and they move for the same reasons whether
the model is local or not. Latency is what a person waiting on the suite actually pays.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from llm_eval.baseline import DEFAULT_TOLERANCE, CaseMovement, Comparison, compare
from llm_eval.generation import Generation
from llm_eval.sampling import Movement, SampleSummary


@dataclass(frozen=True, slots=True)
class RunCost:
    """What a run consumed, aggregated over every draw in it."""

    calls: int
    input_tokens: int
    output_tokens: int
    latencies_ms: tuple[int, ...]
    cost_usd: float

    @property
    def median_latency_ms(self) -> int:
        # Median rather than mean: one model-load stall of several minutes drags a mean
        # far enough to bury the difference the comparison is looking for.
        return round(statistics.median(self.latencies_ms)) if self.latencies_ms else 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def measure_cost(generations: list[Generation]) -> RunCost:
    return RunCost(
        calls=len(generations),
        input_tokens=sum(g.input_tokens or 0 for g in generations),
        output_tokens=sum(g.output_tokens or 0 for g in generations),
        latencies_ms=tuple(g.latency_ms for g in generations),
        cost_usd=sum(g.cost_usd for g in generations),
    )


@dataclass(frozen=True, slots=True)
class RunProfile:
    """One system's scores and consumption over the same dataset."""

    identity: str
    summaries: dict[str, SampleSummary]
    cost: RunCost


def _percent_change(before: float, after: float) -> str:
    if before == 0:
        return "n/a" if after == 0 else "+inf"
    return f"{(after - before) / before:+.0%}"


@dataclass(frozen=True, slots=True)
class PromptDiff:
    baseline: RunProfile
    candidate: RunProfile
    scores: Comparison

    @property
    def improvements(self) -> list[CaseMovement]:
        return [m for m in self.scores.movements if m.movement is Movement.IMPROVED]

    def report(self) -> str:
        base, cand = self.baseline.cost, self.candidate.cost
        lines = [
            f"baseline   {self.baseline.identity}",
            f"candidate  {self.candidate.identity}",
            "",
            "QUALITY",
            f"  aggregate      {self.scores.baseline_rate:.1%} -> "
            f"{self.scores.current_rate:.1%}  ({self.scores.delta:+.1%})",
            f"  regressed      {len(self.scores.regressions)}",
            f"  improved       {len(self.improvements)}",
            f"  unattributable {len(self.scores.unstable)}  "
            f"(unstable in one run or both — the prompt is not the only candidate)",
            "",
            "COST",
            f"  output tokens  {base.output_tokens:,} -> {cand.output_tokens:,}"
            f"  ({_percent_change(base.output_tokens, cand.output_tokens)})",
            f"  input tokens   {base.input_tokens:,} -> {cand.input_tokens:,}"
            f"  ({_percent_change(base.input_tokens, cand.input_tokens)})",
            f"  median latency {base.median_latency_ms / 1000:.1f}s -> "
            f"{cand.median_latency_ms / 1000:.1f}s"
            f"  ({_percent_change(base.median_latency_ms, cand.median_latency_ms)})",
            f"  billed         ${base.cost_usd:.4f} -> ${cand.cost_usd:.4f}"
            f"   (zero on a local model; read the token rows)",
        ]

        if self.scores.regressions:
            lines += ["", "REGRESSED"] + [f"  {m.describe()}" for m in self.scores.regressions]
        if self.improvements:
            lines += ["", "IMPROVED"] + [f"  {m.describe()}" for m in self.improvements]

        lines += ["", self._verdict()]
        return "\n".join(lines)

    def _verdict(self) -> str:
        """A sentence, not a score.

        Deliberately refuses to answer "is v2 better than v1", because that question
        has no answer without knowing what the tokens are worth to whoever is asking.
        """
        quality = self.scores.delta
        token_change = self.candidate.cost.output_tokens - self.baseline.cost.output_tokens
        direction = "up" if token_change > 0 else "down" if token_change < 0 else "flat"
        attributable = len(self.scores.movements) - len(self.scores.unstable)
        return (
            f"Quality {quality:+.1%} on {attributable} attributable case(s); output "
            f"tokens {direction}. Whether that trade is worth taking is not a question "
            f"this tool answers."
        )


def compare_prompts(
    baseline: RunProfile, candidate: RunProfile, tolerance: float = DEFAULT_TOLERANCE
) -> PromptDiff:
    return PromptDiff(
        baseline=baseline,
        candidate=candidate,
        scores=compare(baseline.summaries, candidate.summaries, tolerance),
    )
