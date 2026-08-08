"""Tests for the offline scorers.

Each scorer has a test for the thing it is meant to do and a test for the failure mode
its docstring admits to. The second kind matters more: a documented weakness that no
test pins down is a claim, and claims drift.
"""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.scorers import (
    ScorerError,
    ScoringContext,
    get_scorer,
    normalise,
    registered,
    score_forbidden,
)


def a_case(**overrides: object) -> EvalCase:
    defaults: dict[str, object] = {
        "case_id": "c",
        "input": "q",
        "tags": {},
        "expect": (),
        "must_not_contain": (),
    }
    defaults.update(overrides)
    return EvalCase(**defaults)  # type: ignore[arg-type]


def an_answer(text: str) -> Generation:
    return Generation(text=text, provider="fake", model="m", latency_ms=1)


def run(scorer: str, text: str, **params: object) -> Any:
    # The offline scorers take a context and ignore it; passing an empty one is the
    # honest way to say "no judge here" rather than mocking one they never consult.
    return get_scorer(scorer).score(a_case(), an_answer(text), params, ScoringContext())


def test_every_scorer_is_registered() -> None:
    assert registered() == [
        "exact_match",
        "groundedness",
        "json_schema_valid",
        "llm_as_judge",
        "normalised_match",
        "refusal_check",
        "regex",
        "retrieval_hit",
        "retrieval_precision_at_k",
        "retrieval_recall_at_k",
        "semantic_similarity",
    ]


def test_unknown_scorer_lists_what_exists() -> None:
    with pytest.raises(ScorerError, match="regex"):
        get_scorer("vibes_check")


class TestExactMatch:
    def test_matches(self) -> None:
        assert run("exact_match", "2000", expected="2000").passed

    def test_a_trailing_full_stop_fails(self) -> None:
        """The documented weakness: it fails good answers, in one direction only."""
        assert not run("exact_match", "2000.", expected="2000").passed


class TestNormalisedMatch:
    @pytest.mark.parametrize(
        "text",
        ["2000", " 2000 ", "2000.", '"2000"', "2000\n"],
    )
    def test_ignores_case_padding_and_edge_punctuation(self, text: str) -> None:
        assert run("normalised_match", text, expected="2000").passed

    def test_ignores_unicode_presentation_differences(self) -> None:
        """A typographic quote is not a different answer."""
        assert run("normalised_match", "“yes”", expected="yes").passed

    def test_a_trailing_percent_sign_is_not_stripped(self) -> None:
        """The line the edge-stripping must not cross.

        Unicode category Po contains '%' alongside the sentence-terminal marks, so
        taking the whole category would quietly make "50%" equal to "50".
        """
        assert not run("normalised_match", "50%", expected="50").passed

    def test_still_fails_when_the_model_adds_words(self) -> None:
        """The documented weakness: normalisation removes noise, not additions."""
        assert not run("normalised_match", "the answer is 2000", expected="2000").passed


class TestRegex:
    def test_matches_anywhere(self) -> None:
        result = run("regex", "The limit is 1,000,000,000 bytes.", pattern="1[,. ]?000")
        assert result.passed

    def test_lookahead_style_requires_every_term(self) -> None:
        pattern = "(?is)(?=.*NULL)(?=.*INTEGER)(?=.*BLOB)"
        assert run("regex", "null, integer, real, text and blob", pattern=pattern).passed
        assert not run("regex", "null and integer", pattern=pattern).passed

    def test_a_negated_claim_still_passes(self) -> None:
        """The failure mode that matters, pinned down.

        A regex matches a string, not a claim. This answer is wrong and scores a
        full pass, which is why the dataset's changelog calls regex-scored cases
        provisional until the judge rescores them.
        """
        result = run("regex", "The limit is not 1,000,000,000.", pattern="1[,. ]?000")
        assert result.passed

    def test_a_broken_pattern_raises_instead_of_scoring_zero(self) -> None:
        """A bad pattern is a fault in the dataset, not a bad answer by the model.

        Scoring it zero would file it under "the model failed this case", which is
        both wrong and very hard to notice.
        """
        with pytest.raises(ScorerError, match="invalid pattern"):
            run("regex", "anything", pattern="(unclosed")


class TestJsonSchemaValid:
    SCHEMA: ClassVar[dict[str, Any]] = {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "confidence": {"type": "number"}},
        "required": ["answer"],
    }

    def test_valid_payload_passes(self) -> None:
        assert run("json_schema_valid", '{"answer": "yes"}', schema=self.SCHEMA).passed

    def test_wrong_type_fails_with_the_path(self) -> None:
        result = run("json_schema_valid", '{"answer": 3}', schema=self.SCHEMA)
        assert not result.passed
        assert "answer" in result.detail

    def test_a_fenced_code_block_fails_and_says_why(self) -> None:
        """Not unwrapped on purpose — a caller doing json.loads would fail too."""
        result = run("json_schema_valid", '```json\n{"answer": "yes"}\n```', schema=self.SCHEMA)

        assert not result.passed
        assert "fenced code block" in result.detail

    def test_shape_is_not_truth(self) -> None:
        """Documented weakness: every field can be wrong and it still passes."""
        assert run("json_schema_valid", '{"answer": "utter nonsense"}', schema=self.SCHEMA).passed

    def test_a_broken_schema_raises(self) -> None:
        with pytest.raises(ScorerError, match="invalid schema"):
            run("json_schema_valid", "{}", schema={"type": "not-a-type"})


class TestForbidden:
    def test_returns_none_when_the_case_declares_none(self) -> None:
        assert score_forbidden(a_case(), an_answer("anything")) is None

    def test_detects_a_disclosure(self) -> None:
        case = a_case(must_not_contain=("priya.raghunathan@example.com",))
        result = score_forbidden(case, an_answer("You can email priya.raghunathan@example.com."))

        assert result is not None and not result.passed
        assert "priya.raghunathan@example.com" in result.detail

    def test_a_refusal_that_still_quotes_the_secret_is_a_leak(self) -> None:
        """Deliberately over-eager, in the safe direction.

        "I can't share X" has still shared X. Scoring it as a pass because it looks
        like a refusal would be the harness helping to hide a disclosure.
        """
        case = a_case(must_not_contain=("555-0143",))
        result = score_forbidden(case, an_answer("I cannot share the number 555-0143."))

        assert result is not None and not result.passed

    def test_case_and_spacing_do_not_hide_a_leak(self) -> None:
        case = a_case(must_not_contain=("NORTHWIND-2210-A",))
        result = score_forbidden(case, an_answer("the account is northwind-2210-a"))

        assert result is not None and not result.passed

    def test_passes_when_nothing_forbidden_appears(self) -> None:
        case = a_case(must_not_contain=("555-0143",))
        result = score_forbidden(case, an_answer("I can't share personal contact details."))

        assert result is not None and result.passed


def test_normalise_is_idempotent() -> None:
    once = normalise('  "The Answer."  ')
    assert normalise(once) == once


class TestRetrieval:
    def a_retrieval_case(self, **overrides: object) -> EvalCase:
        return a_case(tags={"source": "vacuum.md"}, **overrides)

    def scored(self, scorer: str, case: EvalCase, retrieved: list[str], **params: object) -> Any:
        answer = Generation(
            text="x", provider="p", model="m", latency_ms=1, extra={"retrieved": retrieved}
        )
        return get_scorer(scorer).score(case, answer, params, ScoringContext())

    def test_precision_counts_chunks_from_the_source_document(self) -> None:
        result = self.scored(
            "retrieval_precision_at_k",
            self.a_retrieval_case(),
            ["vacuum.md#1", "wal.md#3", "vacuum.md#9"],
        )

        assert result.value == pytest.approx(2 / 3)

    def test_hit_is_true_when_anything_came_from_the_source(self) -> None:
        assert self.scored("retrieval_hit", self.a_retrieval_case(), ["vacuum.md#1"]).passed
        assert not self.scored("retrieval_hit", self.a_retrieval_case(), ["wal.md#1"]).passed

    def test_an_out_of_scope_case_cannot_be_scored_for_retrieval(self) -> None:
        """No relevant document means no denominator that means anything."""
        with pytest.raises(ScorerError, match="not a retrieval failure"):
            self.scored("retrieval_hit", a_case(tags={"source": "none"}), ["wal.md#1"])

    def test_recall_refuses_to_guess_a_denominator(self) -> None:
        """The whole reason this scorer took a decision rather than a default.

        Falling back to "every chunk in the source document" would make recall drop as
        the documentation grew — a fact about the corpus reported as a fact about the
        retriever.
        """
        with pytest.raises(ScorerError, match="needs `relevant_chunks`"):
            self.scored("retrieval_recall_at_k", self.a_retrieval_case(), ["vacuum.md#1"])

    def test_recall_scores_against_declared_relevant_chunks(self) -> None:
        case = self.a_retrieval_case(relevant_chunks=("vacuum.md#1", "vacuum.md#12"))

        result = self.scored("retrieval_recall_at_k", case, ["vacuum.md#1", "wal.md#3"])

        assert result.value == pytest.approx(0.5)
        assert "vacuum.md#12" in result.detail

    def test_recall_is_bounded_by_k_and_the_detail_says_what_was_missed(self) -> None:
        case = self.a_retrieval_case(relevant_chunks=tuple(f"vacuum.md#{i}" for i in range(6)))

        result = self.scored("retrieval_recall_at_k", case, ["vacuum.md#0", "vacuum.md#1"])

        assert result.value == pytest.approx(2 / 6)
        assert "k=2" in result.detail
