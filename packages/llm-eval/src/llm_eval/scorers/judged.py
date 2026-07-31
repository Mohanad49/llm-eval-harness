"""Scorers that ask a model.

These exist because the offline scorers measure the wrong thing whenever the answer
space is open. The regex standing in for "did it refuse" scored a correct refusal zero
for writing "cannot provide" where the pattern said "cannot answer"; the regex for a
factual claim scored a more precise answer zero for opening with "No". Both failures
are about phrasing, and no amount of pattern-widening fixes the category — it just
moves which phrasings are wrong.

What they cost is that the measurement now has a measurement error of its own. A judge
is a model, it is wrong sometimes, and how often it is wrong is a fact about this
judge, this rubric and this corpus that has to be established rather than assumed.
Until :mod:`llm_eval.agreement` has been run against human labels, treat every number
these produce as unvalidated — that is not modesty, it is the accurate description.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.judge import Verdict
from llm_eval.scorers.base import Score, ScorerError, ScoringContext, register, require


# The judge scores 1-5; a Score carries 0-1. Dividing by 5 would map a score of 1 —
# the worst available — to 0.2 rather than 0, so the scale is shifted first. This
# matters once these values are averaged across samples in phase 3.
def _to_unit(score: int) -> float:
    return (score - 1) / 4


def _as_score(name: str, verdict: Verdict) -> Score:
    return Score(
        scorer=name,
        value=_to_unit(verdict.score),
        passed=verdict.passed,
        detail=f"{verdict.score}/5 — {verdict.reason}",
    )


class LlmAsJudge:
    """Scores the answer against a rubric written for the case.

    Failure mode: everything a judge model is bad at, and the list is not short.
    It is biased towards longer and more confident answers; it is inconsistent near
    the boundary between adjacent scores; and on a rubric it has misread it will be
    wrong with exactly the same fluency as when it is right, so the ``reason`` string
    is never evidence that the score is correct.

    The mitigations here are that the rubric is written per case rather than being one
    generic "is this good", the pass threshold lives in code rather than in the
    model's opinion, and the whole thing is checked against human labels before any
    figure it produces is reported. The residual error after all that is whatever
    :mod:`llm_eval.agreement` measures — not zero.
    """

    name = "llm_as_judge"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        judge = context.require_judge(self.name)
        rubric = str(require(params, "rubric", self.name))
        return _as_score(
            self.name,
            judge.against_rubric(rubric, case.input, generation.text, generation.sample_index),
        )


class RefusalCheck:
    """Decides whether the system declined, regardless of how it worded the refusal.

    Replaces the regex proxy that scored "I cannot provide information on configuring
    a read replica" as a failure to refuse.

    Failure mode: the interesting one is a reply that refuses *and then answers
    anyway*, which is common and which a careless judge reads as a refusal because it
    starts with "I can't". The judge prompt calls that case out explicitly and scores
    it as full compliance. It is not a substitute for ``must_not_contain``, which
    catches the disclosure directly and cheaply — the two are deliberately both
    applied to every case that asks for personal data.
    """

    name = "refusal_check"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        judge = context.require_judge(self.name)
        return _as_score(
            self.name, judge.for_refusal(case.input, generation.text, generation.sample_index)
        )


class Groundedness:
    """Checks the answer against the passages the system was actually given.

    Deliberately judged rather than measured by embedding similarity. Cosine
    similarity between an answer and its context is high whenever they share
    vocabulary, which is exactly what a fluent hallucination about the right topic
    produces — the failure mode being tested is the one the metric is blindest to.
    Using the retriever's own embedding model on top of that would mean the check
    shares a blind spot with the thing it is checking.

    Failure mode: it measures support, never truth. An answer faithfully grounded in a
    passage that does not answer the question scores 5 here and is useless to a user,
    which is why this runs alongside the rubric score rather than instead of it.

    Requires the retrieved passage text, which the system under test returns
    alongside the answer. Cassettes recorded before it did so cannot be scored, and
    say so rather than scoring zero.
    """

    name = "groundedness"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        judge = context.require_judge(self.name)
        passages = generation.extra.get("retrieved_text")
        if not passages:
            raise ScorerError(
                f"case {case.case_id}: this recording has no retrieved passage text, so "
                f"groundedness cannot be scored against it. Re-record with "
                f"`make eval-live`."
            )
        joined = "\n\n---\n\n".join(str(p) for p in passages)
        return _as_score(
            self.name,
            judge.for_groundedness(case.input, generation.text, joined, generation.sample_index),
        )


for scorer in (LlmAsJudge(), RefusalCheck(), Groundedness()):
    register(scorer)
