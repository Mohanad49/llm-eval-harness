"""The eval suite.

Deliberately thin. Every decision that matters — which cases run, how the answer is
obtained, how it is scored, where the result goes — lives in the harness, so that a
team adopting it writes about this much per suite.

Note what these tests assert, and what they do not. They do not assert that the model
answered well; a bad answer is recorded and reported, not raised. They assert that a
measurement was actually produced: that an answer came back, and that every scorer the
case asked for ran. A green run here means "the evaluation happened", and the scores
printed at the end of it are the result.
"""

from __future__ import annotations

from collections.abc import Callable

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.plugin import eval_case, score_case
from llm_eval.scorers import Score

Recorder = Callable[[Generation, list[Score]], None]


@eval_case("sqlite-qa.v1")
def test_sqlite_qa(case: EvalCase, answer: Generation, record_result: Recorder) -> None:
    scores = score_case(case, answer)
    record_result(answer, scores)

    assert answer.text.strip(), f"{case.case_id}: the system returned an empty answer"
    assert len(scores) >= 1, f"{case.case_id}: no scorer ran"
