"""Scorers: the things that turn an answer into a number.

Importing this package registers every built-in scorer, so `get_scorer` works without
the caller knowing which module a scorer lives in.
"""

from llm_eval.scorers import judged as _judged
from llm_eval.scorers import offline as _offline
from llm_eval.scorers import retrieval as _retrieval
from llm_eval.scorers import similarity as _similarity
from llm_eval.scorers.base import (
    Score,
    Scorer,
    ScorerError,
    ScoringContext,
    get_scorer,
    register,
    registered,
)
from llm_eval.scorers.offline import normalise, score_forbidden

__all__ = [
    "Score",
    "Scorer",
    "ScorerError",
    "ScoringContext",
    "get_scorer",
    "normalise",
    "register",
    "registered",
    "score_forbidden",
]

del _judged, _offline, _retrieval, _similarity
