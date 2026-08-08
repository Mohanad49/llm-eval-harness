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

**recall@k needs chunk-level labels and refuses to guess them.** Recall is a fraction
of *all* relevant items retrieved, so it needs to know which chunks those are. At
document level the denominator would be "every chunk in the source document" — thirty
or more for the longer pages — so a retriever asked for three chunks could never score
above 0.1, and the number would fall as the documentation grew, which is a fact about
the corpus rather than about the retriever.

So :class:`RetrievalRecallAtK` requires each case to name its `relevant_chunks` and
raises when they are absent, rather than substituting the coarse denominator and
reporting the result as recall. No case in this repository declares them — that is
roughly 398 chunks to read against 45 questions — so the scorer is implemented, tested
and unused, which is the honest state and is stated in the dataset changelog.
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

    Failure mode: it is the most optimistic measure in this module, and deliberately.
    One on-topic chunk out of three scores a full pass, and so does one chunk from the
    right page that says nothing about the question — document-level relevance cannot
    tell those apart. A passing hit means "a correct answer was not impossible", never
    "the context was sufficient", and reading it as the latter is how a retrieval
    problem gets filed as a generation problem.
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


class RetrievalRecallAtK:
    """The fraction of a case's known-relevant chunks that retrieval returned.

    Failure mode: it is bounded by k. A case with six relevant chunks can never exceed
    0.5 at k=3, so a low recall may describe the *setting* rather than the retriever,
    and the two are indistinguishable from the number alone. Read it alongside k, and
    never compare recall between runs with different top-k.
    """

    name = "retrieval_recall_at_k"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        if not case.relevant_chunks:
            raise ScorerError(
                f"case {case.case_id}: retrieval_recall_at_k needs `relevant_chunks` on "
                f"the case. There is no honest denominator without them — using every "
                f"chunk in the source document would make recall fall as the "
                f"documentation grows, which says nothing about the retriever."
            )
        chunks = set(_retrieved(generation, case, self.name))
        relevant = set(case.relevant_chunks)
        found = chunks & relevant
        recall = len(found) / len(relevant)
        threshold = float(params.get("threshold", 1.0))
        return Score(
            scorer=self.name,
            value=recall,
            passed=recall >= threshold,
            detail=(
                f"{len(found)}/{len(relevant)} relevant chunk(s) retrieved at k="
                f"{len(chunks)}; missed {sorted(relevant - chunks) or 'none'}"
            ),
        )


for scorer in (RetrievalPrecisionAtK(), RetrievalHit(), RetrievalRecallAtK()):
    register(scorer)
