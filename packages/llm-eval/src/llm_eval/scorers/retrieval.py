"""Scoring the retrieval stage on its own.

These exist because a retrieval failure and a generation failure need opposite fixes,
and from the final answer alone they are indistinguishable. `vacuum-rowids` is the
worked example: the corpus answers the question, the retriever returned three passages
from the wrong two documents, and the model — correctly, given what it was handed —
said the material did not cover it. Scored on the answer alone that reads as a model
that does not know about VACUUM, and the obvious next move is to improve a prompt that
was working perfectly.

Relevance is judged at **document** level, from each case's `tags.source`. That is
coarse and is not pretending otherwise: a chunk from the right document about a
different section counts as relevant here, so precision is an optimistic bound.
Chunk-level relevance would need someone to read all 398 chunks against all 45
questions, and a coarse metric whose coarseness is written down is worth more than a
precise one nobody has the labels for.

**There is no recall@k here, on purpose.** Recall needs a count of all relevant items,
and at document level that count is "every chunk in the source document" — thirty or
more for the longer pages. A retriever asked for three chunks can never score above
0.1, and the number would fall as the source document got longer, which is a fact
about the documentation rather than about the retriever. A metric that moves for
reasons unrelated to the thing it names is worse than an absent one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.scorers.base import Score, ScorerError, ScoringContext, register

# Cases whose answer is not in the corpus at all. Retrieval cannot be scored for
# these: there is no relevant document, so precision has no denominator that means
# anything, and a retriever that returned nothing useful was behaving correctly.
NO_SOURCE = {"none", "", None}


def _retrieved(generation: Generation, case: EvalCase, scorer: str) -> Sequence[str]:
    chunks = generation.extra.get("retrieved")
    if chunks is None:
        raise ScorerError(
            f"case {case.case_id}: this recording has no retrieved chunk ids, so "
            f"{scorer} cannot be scored against it. Re-record with `make eval-live`."
        )
    return [str(c) for c in chunks]


def _source(case: EvalCase, scorer: str) -> str:
    source = case.tags.get("source")
    if source in NO_SOURCE:
        raise ScorerError(
            f"case {case.case_id}: tagged source={source!r}, meaning the corpus does "
            f"not contain the answer. {scorer} has nothing to measure here — an "
            f"out-of-scope case is not a retrieval failure."
        )
    return str(source)


class RetrievalPrecisionAtK:
    """The fraction of retrieved chunks that came from the case's source document.

    Failure mode: document-level relevance makes this an optimistic bound. A chunk
    from the right page about an unrelated section scores as a hit, so a case can show
    precision 1.0 and still not contain a sentence that answers the question. Read it
    as "how much of the context was even on topic", never as "the context was
    sufficient" — :class:`RetrievalHit` and the groundedness judge cover different
    parts of that gap.
    """

    name = "retrieval_precision_at_k"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        chunks = _retrieved(generation, case, self.name)
        source = _source(case, self.name)
        if not chunks:
            return Score(self.name, 0.0, False, "nothing was retrieved")

        hits = [c for c in chunks if c.split("#", 1)[0] == source]
        precision = len(hits) / len(chunks)
        threshold = float(params.get("threshold", 1.0 / len(chunks)))
        return Score(
            scorer=self.name,
            value=precision,
            # Default threshold is "at least one relevant chunk", which is the weakest
            # claim worth making and the one a case can be expected to meet. A dataset
            # that wants more says so.
            passed=precision >= threshold,
            detail=f"{len(hits)}/{len(chunks)} from {source} (retrieved: {', '.join(chunks)})",
        )


class RetrievalHit:
    """Whether any retrieved chunk came from the source document.

    The metric that actually predicts whether a correct answer was possible. A run
    where this is 0 could not have produced a grounded answer no matter how good the
    generator was, so a low score here explains a low score everywhere else and should
    be read first.
    """

    name = "retrieval_hit"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        chunks = _retrieved(generation, case, self.name)
        source = _source(case, self.name)
        hit = any(c.split("#", 1)[0] == source for c in chunks)
        return Score(
            scorer=self.name,
            value=1.0 if hit else 0.0,
            passed=hit,
            detail=(
                f"retrieved from {source}"
                if hit
                else f"nothing from {source}; got {', '.join(chunks) or 'nothing'}"
            ),
        )


for scorer in (RetrievalPrecisionAtK(), RetrievalHit()):
    register(scorer)
