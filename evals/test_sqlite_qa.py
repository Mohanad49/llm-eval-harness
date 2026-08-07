"""The eval suite.

Deliberately thin. Every decision that matters — which cases run, how the answer is
obtained, how it is scored, where the result goes — lives in the harness, so that a
team adopting it writes about this much per suite.

Note what these tests assert, and what they do not. They do not assert that the model
answered well; a bad answer is recorded and reported, not raised. They assert that a
measurement was actually produced: that an answer came back, and that every scorer the
case asked for ran. A green run here means "the evaluation happened", and the scores
printed at the end of it are the result.

**This suite runs `v1`, not `v2`.** v2 is the better dataset — every case has a rubric,
and the open-ended ones are scored by the judge rather than by a regex that measures
phrasing. It is not wired in here yet because judging 45 cases on this hardware takes
hours, and a default `make eval` that either fails on missing judge verdicts or spends
an afternoon producing them is a command nobody runs. v2 becomes this suite's dataset
once its verdicts are recorded and committed; until then it is exercised through
`llm-eval judge`.
"""

from __future__ import annotations

from collections.abc import Callable

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.plugin import eval_case, score_case
from llm_eval.scorers import Score, ScoringContext

Recorder = Callable[[list[tuple[Generation, list[Score]]]], None]


@eval_case("sqlite-qa.v1")
def test_sqlite_qa(
    case: EvalCase,
    answers: list[Generation],
    record_result: Recorder,
    scoring_context: ScoringContext,
) -> None:
    scored = [(answer, score_case(case, answer, scoring_context)) for answer in answers]
    record_result(scored)

    for answer, scores in scored:
        assert answer.text.strip(), (
            f"{case.case_id} sample {answer.sample_index}: the system returned an empty answer"
        )
        assert len(scores) >= 1, f"{case.case_id}: no scorer ran"
