"""Semantic similarity between an answer and a reference answer.

This scorer has **no default threshold**, and refuses to run without one. That is the
whole design decision, and it is deliberately inconvenient.

A similarity threshold is not a property of the metric. It is a property of the
particular embedding model, the particular corpus and the particular length and style
of the answers being compared. Cosine similarity between two unrelated sentences from
the same technical corpus routinely lands around 0.5 — measured, not guessed: two
plainly different sentences from the SQLite documentation scored 0.48 during
development — so a plausible-looking default like "0.8 means the same" is a number that
has been calibrated against nothing. Shipping one would let every user of this harness
inherit a threshold that was never true for their data and never checked.

So the dataset has to state it, and `llm-eval calibrate` exists to work out what to
state: it reports the similarity distribution over pairs already known to match and
pairs already known not to, so a threshold can be chosen from data rather than from
the feel of the number.

The embedding model is pinned by name for the same reason the retriever's is. The
model is part of the definition of every number this scorer produces; swapping it
moves every score with nothing else having changed.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation
from llm_eval.scorers.base import Score, ScorerError, ScoringContext, register, require

# Deliberately the same model the retriever uses. That would be a mistake for
# groundedness — checking an answer against its context with the embedding model that
# chose the context shares a blind spot with the thing being checked — but this scorer
# compares an answer to a reference answer written by a human, and the retriever plays
# no part in that comparison.
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"


@lru_cache(maxsize=2)
def _embedder(model_name: str) -> Any:
    # Imported here rather than at module scope: loading fastembed pulls in
    # onnxruntime, and the offline scorers must stay importable on a machine that
    # cannot install it.
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:  # pragma: no cover - depends on how the extra installed
        raise ScorerError(
            "semantic_similarity needs the `embeddings` extra: uv sync --all-extras"
        ) from exc

    return TextEmbedding(model_name=model_name)


def cosine(a: str, b: str, model_name: str = DEFAULT_EMBEDDING_MODEL) -> float:
    import numpy as np

    vectors = list(_embedder(model_name).embed([a, b]))
    first = np.asarray(vectors[0], dtype=np.float32)
    second = np.asarray(vectors[1], dtype=np.float32)
    denominator = float(np.linalg.norm(first) * np.linalg.norm(second))
    if denominator == 0.0:
        return 0.0
    return float(np.dot(first, second) / denominator)


class SemanticSimilarity:
    """Cosine similarity between the answer and a reference answer.

    Failure mode: it measures topical overlap, not agreement. "VACUUM may change
    rowids" and "VACUUM never changes rowids" share almost every content word and score
    very highly against each other — the embedding has no representation of the
    negation that reverses the meaning. It is the same blind spot the regex scorer has,
    arrived at from the opposite direction, and it means this scorer cannot be trusted
    on any case where the difference between right and wrong is a polarity.

    Its honest use is as a cheap filter for answers that are about the wrong thing
    entirely, and as a partial-credit signal alongside a judge. It is not a
    correctness metric.
    """

    name = "semantic_similarity"

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
        context: ScoringContext,
    ) -> Score:
        reference = str(require(params, "reference", self.name))
        if "threshold" not in params:
            raise ScorerError(
                f"case {case.case_id}: semantic_similarity needs an explicit "
                f"`threshold`. There is no corpus-independent default — unrelated "
                f"sentences from one technical corpus sit near 0.5 — so a default here "
                f"would be a number calibrated against nothing. Run "
                f"`llm-eval calibrate` to choose one from data."
            )
        threshold = float(params["threshold"])
        model_name = str(params.get("embedding_model", DEFAULT_EMBEDDING_MODEL))

        similarity = cosine(generation.text, reference, model_name)
        return Score(
            scorer=self.name,
            # The raw similarity, not a rescaling of it against the threshold. A
            # reader comparing two runs needs the number the model produced; folding
            # the threshold into the value would hide a scorer whose threshold moved.
            value=max(0.0, min(1.0, similarity)),
            passed=similarity >= threshold,
            detail=f"cosine {similarity:.3f} against threshold {threshold:.3f} ({model_name})",
        )


register(SemanticSimilarity())
