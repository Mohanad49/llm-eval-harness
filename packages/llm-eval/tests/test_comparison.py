"""Tests for prompt-version comparison.

The point of most of these is that the report refuses to answer the question people
want answered, and says so.
"""

from __future__ import annotations

from llm_eval.comparison import RunProfile, compare_prompts, measure_cost
from llm_eval.generation import Generation
from llm_eval.sampling import SampleSummary


def generations(count: int, out_tokens: int, latency_ms: int) -> list[Generation]:
    return [
        Generation(
            text="x",
            provider="ragbot",
            model="m",
            latency_ms=latency_ms,
            input_tokens=500,
            output_tokens=out_tokens,
        )
        for _ in range(count)
    ]


def profile(name: str, cases: dict[str, int], out_tokens: int = 50, latency: int = 1000):
    return RunProfile(
        identity=name,
        summaries={c: SampleSummary(p, 5) for c, p in cases.items()},
        cost=measure_cost(generations(len(cases) * 5, out_tokens, latency)),
    )


class TestCost:
    def test_median_latency_ignores_a_single_stall(self) -> None:
        """One model-load stall drags a mean far enough to bury a real difference."""
        stalled = generations(9, 50, 1000) + generations(1, 50, 400_000)

        assert measure_cost(stalled).median_latency_ms == 1000

    def test_an_empty_run_has_no_latency(self) -> None:
        assert measure_cost([]).median_latency_ms == 0


class TestReport:
    def test_quality_and_cost_are_both_present(self) -> None:
        """The omission this module exists to prevent."""
        diff = compare_prompts(
            profile("v1", {"a": 5, "b": 0}, out_tokens=40),
            profile("v2", {"a": 5, "b": 5}, out_tokens=120),
        )
        report = diff.report()

        assert "QUALITY" in report
        assert "COST" in report
        assert "output tokens" in report

    def test_the_verdict_declines_to_pick_a_winner(self) -> None:
        """There is no exchange rate between pass rate and tokens.

        A tool that produced one would be publishing an opinion as a measurement.
        """
        diff = compare_prompts(profile("v1", {"a": 0}), profile("v2", {"a": 5}))

        assert "not a question this tool answers" in diff.report()

    def test_an_unstable_case_is_not_credited_to_the_prompt(self) -> None:
        """The moment someone most wants to believe their change worked."""
        diff = compare_prompts(profile("v1", {"a": 3}), profile("v2", {"a": 5}))

        assert diff.improvements == []
        assert len(diff.scores.unstable) == 1
        assert "unattributable 1" in diff.report()

    def test_a_stable_improvement_is_credited(self) -> None:
        diff = compare_prompts(profile("v1", {"a": 0}), profile("v2", {"a": 5}))

        assert [m.case_id for m in diff.improvements] == ["a"]

    def test_billed_cost_says_it_is_zero_for_a_reason(self) -> None:
        """Otherwise a reader concludes the comparison found no cost difference."""
        diff = compare_prompts(profile("v1", {"a": 5}), profile("v2", {"a": 5}))

        assert "zero on a local model" in diff.report()

    def test_a_quality_gain_that_costs_tokens_shows_both(self) -> None:
        """The scenario from the brief, in one assertion."""
        diff = compare_prompts(
            profile("v1", {"a": 0, "b": 5, "c": 5}, out_tokens=50),
            profile("v2", {"a": 5, "b": 5, "c": 5}, out_tokens=150),
        )
        report = diff.report()

        assert "+33.3%" in report
        assert "+200%" in report
