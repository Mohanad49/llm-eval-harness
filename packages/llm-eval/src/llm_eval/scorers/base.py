"""The scorer interface and registry.

A scorer returns a number between 0 and 1 rather than a boolean, even when it is only
ever going to return one or the other. The reason is what happens above it: a case is
run N times, and the case's score is the mean of its samples. With booleans that mean
would have to be reconstructed by counting, and every scorer that *can* express
partial credit — semantic similarity, a rubric-scored judge, retrieval precision —
would have to be special-cased. Starting with a float costs nothing and stops the
aggregation layer from being rewritten when the first non-binary scorer arrives.

Every scorer documents its own failure mode in its docstring. Not what it does — what
it gets wrong, and when. A scorer whose failure mode nobody has written down is a
measurement nobody has calibrated.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from llm_eval.datasets import EvalCase
from llm_eval.generation import Generation


class ScorerError(RuntimeError):
    """A scorer was misconfigured — a missing parameter, a bad pattern."""


@dataclass(frozen=True, slots=True)
class Score:
    scorer: str
    value: float
    passed: bool
    # Why it landed where it did, in words. Read by a human looking at one failing
    # case in a report; a score with no explanation sends them to the source.
    detail: str


class Scorer(Protocol):
    name: str

    def score(
        self,
        case: EvalCase,
        generation: Generation,
        params: Mapping[str, Any],
    ) -> Score: ...


_REGISTRY: dict[str, Scorer] = {}


def register(scorer: Scorer) -> None:
    if scorer.name in _REGISTRY:
        raise ScorerError(f"two scorers are registered as {scorer.name!r}")
    _REGISTRY[scorer.name] = scorer


def get_scorer(name: str) -> Scorer:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ScorerError(f"no scorer named {name!r}. Registered: {sorted(_REGISTRY)}") from None


def registered() -> list[str]:
    return sorted(_REGISTRY)


def require(params: Mapping[str, Any], key: str, scorer: str) -> Any:
    if key not in params:
        raise ScorerError(f"{scorer} needs a {key!r} parameter")
    return params[key]
