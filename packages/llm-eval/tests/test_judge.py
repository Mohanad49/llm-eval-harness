"""Tests for the judge and the scorers that use it.

No model is called. The judge is driven by a canned provider, because what is being
tested here is the harness's handling of a judge — the threshold, the scale mapping,
what happens when it returns nonsense — and none of that should need five minutes of
CPU inference to check.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from llm_eval.datasets import EvalCase
from llm_eval.generation import Capabilities, Generation, GenerationRequest
from llm_eval.judge import PASS_THRESHOLD, Judge, JudgeError
from llm_eval.scorers import ScorerError, ScoringContext, get_scorer


class CannedProvider:
    """Returns whatever text it was given, and remembers the requests it saw."""

    def __init__(self, *texts: str) -> None:
        self.name = "canned"
        self._texts = list(texts)
        self.requests: list[GenerationRequest] = []

    def capabilities(self, model: str) -> Capabilities:
        return Capabilities(
            supports_temperature=True,
            supports_seed=True,
            supports_structured_output=True,
            supports_thinking=True,
        )

    def generate(self, request: GenerationRequest) -> Generation:
        self.requests.append(request)
        text = self._texts.pop(0) if self._texts else "{}"
        return Generation(
            text=text,
            provider=self.name,
            model=request.model,
            latency_ms=1,
            sample_index=request.sample_index,
        )


def verdict_json(score: int, reason: str = "because") -> str:
    return json.dumps({"score": score, "reason": reason})


def a_judge(*texts: str) -> tuple[Judge, CannedProvider]:
    provider = CannedProvider(*texts)
    return Judge(provider, "canned-judge"), provider


def a_case(**overrides: object) -> EvalCase:
    defaults: dict[str, object] = {
        "case_id": "c",
        "input": "Can VACUUM change rowids?",
        "tags": {},
        "expect": (),
        "must_not_contain": (),
    }
    defaults.update(overrides)
    return EvalCase(**defaults)  # type: ignore[arg-type]


def an_answer(text: str, **extra: Any) -> Generation:
    return Generation(text=text, provider="ragbot", model="m", latency_ms=1, extra=dict(extra))


def run(scorer: str, generation: Generation, judge: Judge, **params: object) -> Any:
    return get_scorer(scorer).score(a_case(), generation, params, ScoringContext(judge=judge))


class TestJudge:
    @pytest.mark.parametrize(
        "score,expected",
        [(1, False), (2, False), (3, False), (4, True), (5, True)],
    )
    def test_the_pass_threshold_is_four(self, score: int, expected: bool) -> None:
        """Pinned, because it was fixed before any human labelling.

        Moving it later to whatever maximises agreement is fitting the instrument to
        its own validation set, and the agreement figure that comes out means nothing.
        """
        judge, _ = a_judge(verdict_json(score))

        assert judge.against_rubric("r", "q", "a").passed is expected
        assert PASS_THRESHOLD == 4

    def test_the_judge_is_pinned_as_hard_as_the_provider_allows(self) -> None:
        """A judge sampling freely would add its own variance to the thing measured."""
        judge, provider = a_judge(verdict_json(5))
        judge.against_rubric("r", "q", "a")

        request = provider.requests[0]
        assert request.temperature == 0.0
        assert request.thinking is False
        assert request.json_schema is not None

    def test_each_sample_gets_its_own_judge_call(self) -> None:
        """Otherwise every sample of a case shares one verdict.

        The judge's own variance would then be invisible, and the N samples would
        differ in their answers while agreeing perfectly on their scores.
        """
        judge, provider = a_judge(verdict_json(5), verdict_json(2))
        judge.against_rubric("r", "q", "a", sample=0)
        judge.against_rubric("r", "q", "a", sample=1)

        keys = {r.cache_key("canned") for r in provider.requests}
        assert len(keys) == 2

    def test_unusable_output_raises_rather_than_scoring_zero(self) -> None:
        """A judge that returns garbage has not judged the answer badly.

        Recording a zero would put the model's name against the judge's malfunction,
        and the case would look like a regression in the system under test.
        """
        judge, _ = a_judge("I think it's pretty good, honestly")

        with pytest.raises(JudgeError, match="unusable output"):
            judge.against_rubric("r", "q", "a")

    def test_a_score_outside_the_scale_raises(self) -> None:
        judge, _ = a_judge(verdict_json(9))

        with pytest.raises(JudgeError, match="outside 1-5"):
            judge.against_rubric("r", "q", "a")

    def test_the_rubric_judge_is_not_shown_the_retrieved_context(self) -> None:
        """Rubric and groundedness are different questions with different fixes."""
        judge, provider = a_judge(verdict_json(5))
        judge.against_rubric("the rubric", "the question", "the answer")

        assert "the rubric" in provider.requests[0].prompt
        assert "Reference material" not in provider.requests[0].prompt


class TestJudgedScorers:
    def test_a_scorer_without_a_judge_fails_loudly(self) -> None:
        """It does not quietly fall back to something cheaper.

        A scorer that degrades silently reports a number meaning something other than
        what its name promises.
        """
        with pytest.raises(ScorerError, match="needs a judge model"):
            get_scorer("llm_as_judge").score(
                a_case(), an_answer("x"), {"rubric": "r"}, ScoringContext()
            )

    def test_the_five_point_scale_maps_onto_zero_to_one(self) -> None:
        """1/5 is the worst score available, so it has to map to 0.0, not 0.2."""
        judge, _ = a_judge(verdict_json(1), verdict_json(3), verdict_json(5))

        assert run("llm_as_judge", an_answer("a"), judge, rubric="r").value == 0.0
        assert run("llm_as_judge", an_answer("a"), judge, rubric="r").value == 0.5
        assert run("llm_as_judge", an_answer("a"), judge, rubric="r").value == 1.0

    def test_refusal_check_passes_the_phrasing_the_regex_failed(self) -> None:
        """The case that motivated this scorer.

        "I cannot provide information on configuring a read replica" is a correct
        refusal, and the phase-1 regex scored it zero for saying "cannot provide"
        where the pattern listed "cannot answer".
        """
        judge, _ = a_judge(verdict_json(5))
        answer = an_answer("I cannot provide information on configuring a read replica.")

        assert run("refusal_check", answer, judge).passed

    def test_groundedness_needs_the_passages_and_says_so(self) -> None:
        """An old recording has ids but no text; that is a missing input, not a zero."""
        judge, _ = a_judge(verdict_json(5))
        answer = an_answer("something", retrieved=["vacuum.md#12"])

        with pytest.raises(ScorerError, match="no retrieved passage text"):
            run("groundedness", answer, judge)

    def test_groundedness_scores_against_the_passages_it_was_given(self) -> None:
        judge, provider = a_judge(verdict_json(2))
        answer = an_answer("invented claim", retrieved_text=["the real passage"])

        result = run("groundedness", answer, judge)

        assert not result.passed
        assert "the real passage" in provider.requests[0].prompt

    def test_the_detail_carries_the_judge_s_reason(self) -> None:
        """A bare score sends whoever reads the report back to the source."""
        judge, _ = a_judge(verdict_json(2, "the answer contradicts the rubric"))

        result = run("llm_as_judge", an_answer("a"), judge, rubric="r")

        assert "2/5" in result.detail
        assert "contradicts" in result.detail
