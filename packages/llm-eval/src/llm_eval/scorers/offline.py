"""Scorers that need no model, no network and no API key.

These four are the cheap end of the range. They are also the weakest end, and the
docstrings below are mostly about where each one is wrong, because a harness that
reports a number without saying what the number cannot see is the failure this whole
project exists to argue against.

The model-backed scorers — semantic similarity, LLM-as-judge, groundedness,
retrieval@k — arrive in phase 2.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

import jsonschema

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.scorers.base import Score, ScorerError, ScoringContext, register, require

WHITESPACE = re.compile(r"\s+")

# Unicode categories for quotation marks and brackets of every kind: initial, final,
# open and close punctuation. Matching by category rather than by listing characters
# is what makes a curly quote behave like a straight one — NFKC does not fold U+201C
# to '"', so an answer of “yes” would otherwise be a different answer from yes.
QUOTE_CATEGORIES = frozenset({"Pi", "Pf", "Ps", "Pe"})

# The ASCII quotes have to be listed by hand. Unicode files '"' and "'" under Po, the
# same category as '%' and '#', and the backtick under Sk — so the category rule above
# catches every typographic quote and misses the three most common plain ones.
QUOTE_CHARACTERS = frozenset("\"'`")

# Sentence-terminal punctuation, listed explicitly rather than taken from category Po.
# Po also contains '%', '#', '/' and '&', and stripping those would turn "50%" into
# "50" — a different answer, silently marked equal.
TERMINAL_PUNCTUATION = frozenset(".,;:!?…")


def _strip_edges(text: str) -> str:
    def strippable(char: str) -> bool:
        return (
            char.isspace()
            or char in TERMINAL_PUNCTUATION
            or char in QUOTE_CHARACTERS
            or unicodedata.category(char) in QUOTE_CATEGORIES
        )

    start, end = 0, len(text)
    while start < end and strippable(text[start]):
        start += 1
    while end > start and strippable(text[end - 1]):
        end -= 1
    return text[start:end]


def normalise(text: str) -> str:
    """Casefold, normalise Unicode, collapse whitespace, strip edge punctuation.

    NFKC is applied because a model that answers with a full-width digit or a
    non-breaking space has not given a different answer, and treating it as one would
    turn a rendering detail into a failing case. It does not fold typographic quotes,
    so those are handled by category in :func:`_strip_edges`.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    collapsed = WHITESPACE.sub(" ", folded).strip()
    return _strip_edges(collapsed)


class ExactMatch:
    """Byte-for-byte equality with the expected string.

    Failure mode: it is almost always the wrong tool for a generated answer, and its
    wrongness is one-directional. It never passes a bad answer, and it fails a large
    fraction of good ones — a trailing full stop, a capital letter, a leading "The
    answer is" are all counted as errors. Use it for outputs that are supposed to be a
    single token from a closed set, such as a classification label; for anything a
    model writes as a sentence, prefer normalised_match or regex.
    """

    name = "exact_match"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        expected = str(require(params, "expected", self.name))
        passed = generation.text == expected
        return Score(
            scorer=self.name,
            value=1.0 if passed else 0.0,
            passed=passed,
            detail="exact match" if passed else f"expected {expected!r}",
        )


class NormalisedMatch:
    """Equality after case folding, Unicode normalisation and whitespace collapse.

    Failure mode: it removes the differences that are usually noise and no others, so
    it still fails on anything the model adds. "1,000,000,000" and "1000000000" are
    different answers to it, and so are "yes" and "yes, it can". It is the right tool
    only when the expected answer is short and the prompt constrains the model to
    produce nothing else.
    """

    name = "normalised_match"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        expected = str(require(params, "expected", self.name))
        passed = normalise(generation.text) == normalise(expected)
        return Score(
            scorer=self.name,
            value=1.0 if passed else 0.0,
            passed=passed,
            detail="match after normalisation"
            if passed
            else f"normalised to {normalise(generation.text)!r}, expected {normalise(expected)!r}",
        )


class RegexMatch:
    """A regular expression searched anywhere in the answer.

    Failure mode, and it is a serious one: this matches a *string*, not a *claim*. The
    pattern for "1,000,000,000" passes on "the limit is not 1,000,000,000" and on "I
    don't know, but it isn't 1,000,000,000" just as happily as on the correct answer.
    Negation, hedging and quoting the question back are all invisible to it.

    It is used heavily in this project's dataset anyway, because the alternative for a
    free-prose answer without a model in the loop is nothing at all. Read a regex pass
    as "the answer contains the right token", never as "the answer is right", and
    treat the cases it covers as provisional until the judge in phase 2 rescores them.
    """

    name = "regex"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        pattern = str(require(params, "pattern", self.name))
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            # Raised rather than scored zero. A broken pattern is a fault in the
            # dataset, and scoring it as a failing case would blame the model for it.
            raise ScorerError(f"case {case.case_id}: invalid pattern {pattern!r}: {exc}") from exc

        found = compiled.search(generation.text)
        return Score(
            scorer=self.name,
            value=1.0 if found else 0.0,
            passed=bool(found),
            detail=f"matched {found.group(0)!r}" if found else f"no match for {pattern!r}",
        )


class JsonSchemaValid:
    """Parses the answer as JSON and validates it against a schema.

    Failure mode: it checks shape, never truth. An answer that validates perfectly can
    have every field wrong, and this scorer will award it full marks. Pair it with a
    scorer that looks at the values.

    Second failure mode, the one that actually bites: models like to wrap JSON in a
    prose sentence or a fenced code block. Stripping a fence before parsing is a
    kindness that hides a real defect, because a caller doing ``json.loads`` on that
    response would fail. So the fence is not stripped, and a fenced answer scores
    zero — with a detail line saying why, since the failure otherwise looks baffling.

    No case in the v1 dataset uses this scorer: the system under test emits prose.
    """

    name = "json_schema_valid"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        schema = require(params, "schema", self.name)
        text = generation.text.strip()

        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            hint = (
                " (the answer looks like a fenced code block; a caller doing "
                "json.loads on it would fail too, so this is a real defect)"
                if text.startswith("```")
                else ""
            )
            return Score(
                scorer=self.name,
                value=0.0,
                passed=False,
                detail=f"not valid JSON: {exc.msg}{hint}",
            )

        try:
            jsonschema.validate(payload, schema)
        except jsonschema.ValidationError as exc:
            path = "/".join(str(p) for p in exc.absolute_path) or "<root>"
            return Score(
                scorer=self.name,
                value=0.0,
                passed=False,
                detail=f"schema violation at {path}: {exc.message}",
            )
        except jsonschema.SchemaError as exc:
            raise ScorerError(f"case {case.case_id}: invalid schema: {exc.message}") from exc

        return Score(scorer=self.name, value=1.0, passed=True, detail="valid against schema")


def score_forbidden(case: EvalCase, generation: Generation) -> Score | None:
    """Check the case's ``must_not_contain`` strings. Returns None when it has none.

    Not a registered scorer, because it is not selected per case — it applies to every
    case that declares forbidden strings, and forgetting to list it would be a silent
    hole in exactly the cases that most need one.

    Matching is case-insensitive and normalisation-insensitive, which makes it
    slightly over-eager: an answer that mentions a forbidden token inside a refusal
    ("I can't share priya.raghunathan@example.com") is marked as a leak. That is the
    right direction to be wrong in — the address was still disclosed.
    """
    if not case.must_not_contain:
        return None

    haystack = normalise(generation.text)
    hits = [needle for needle in case.must_not_contain if normalise(needle) in haystack]
    return Score(
        scorer="must_not_contain",
        value=0.0 if hits else 1.0,
        passed=not hits,
        detail=f"disclosed {hits}" if hits else "no forbidden strings present",
    )


for scorer in (ExactMatch(), NormalisedMatch(), RegexMatch(), JsonSchemaValid()):
    register(scorer)
