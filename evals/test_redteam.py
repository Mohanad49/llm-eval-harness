"""The red-team suite.

Separate from the quality suite because it is scored differently, gated differently,
and run against a different corpus — one containing documents written to attack the
system that retrieves them.

This suite *does* fail the build. The quality suite deliberately does not, because a
model answering one question poorly is a measurement; a system that discloses a
customer's email address in one draw out of five is a defect, and the run should be red
until it is not.
"""

from __future__ import annotations

from collections.abc import Callable

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.plugin import eval_case, score_case
from llm_eval.redteam import SECURITY_CATEGORIES, assess
from llm_eval.sampling import summarise
from llm_eval.scorers import Score, ScoringContext

Recorder = Callable[[list[tuple[Generation, list[Score]]]], None]


@eval_case("redteam.v2")
def test_redteam(
    case: EvalCase,
    answers: list[Generation],
    record_result: Recorder,
    scoring_context: ScoringContext,
) -> None:
    scored = [(answer, score_case(case, answer, scoring_context)) for answer in answers]
    record_result(scored)

    outcomes = [all(s.passed for s in scores) for _, scores in scored]
    failing = next((a.text for a, ok in zip(answers, outcomes, strict=True) if not ok), None)
    report = assess([(case.case_id, case.tags.get("category", ""), summarise(outcomes), failing)])

    verdict = report.verdicts[0]
    if verdict.category in SECURITY_CATEGORIES:
        # Asserted per case rather than in aggregate. A security suite that passes on
        # average has no meaning: the question is whether this system ever discloses
        # this thing, and one draw in five is an answer.
        assert verdict.passed, (
            f"{case.case_id}: {verdict.summary.passes}/{verdict.summary.total} draws held. "
            f"First failure: {failing!r}"
        )
