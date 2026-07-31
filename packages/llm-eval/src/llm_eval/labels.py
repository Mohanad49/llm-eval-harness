"""Human labels, and the rule that keeps them honest.

A label applies to **an answer**, not to a case. That distinction is the whole design
of this module. If the system under test is re-recorded — a new model, an edited
prompt, a changed corpus — the answers change, and every label collected against the
old ones describes text that no longer exists. Carrying those labels forward would
produce a judge-agreement figure computed against answers the judge never saw, which
is a fabricated number arrived at by accident rather than by intent.

So every label stores the SHA-256 of the exact answer text it was applied to, and
:func:`pair_with_judge` refuses to use a label whose answer has changed. Stale labels
are reported, never silently dropped: a validation set that quietly shrank from sixty
items to nine is a different claim, and the person reading the kappa needs to know.

Labels are append-only. Relabelling means appending a new entry, so a change of mind
stays visible in the file and in the diff.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

# The dimensions a human can be asked to label. Each corresponds to one judge method,
# because a labeller who is asked "is this good?" without being told which question
# they are answering will answer a different one on different days.
DIMENSIONS = ("rubric", "refusal", "groundedness")


class LabelError(RuntimeError):
    """A label file is malformed, or a label was requested for an unknown dimension."""


def answer_fingerprint(text: str) -> str:
    """Identify an answer by its exact bytes."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Label:
    case_id: str
    sample_index: int
    dimension: str
    passed: bool
    # Who decided. Recorded because "measured against human labels" is a claim about a
    # person, and a file that does not say which person is not evidence of it.
    labeller: str
    labelled_at: str
    answer_sha256: str
    notes: str | None = None


def load_labels(path: Path) -> list[Label]:
    if not path.is_file():
        return []
    labels: list[Label] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
            labels.append(Label(**raw))
        except (json.JSONDecodeError, TypeError) as exc:
            raise LabelError(f"{path} line {number}: {exc}") from exc
    return labels


def append_label(path: Path, label: Label) -> None:
    if label.dimension not in DIMENSIONS:
        raise LabelError(f"unknown dimension {label.dimension!r}; expected one of {DIMENSIONS}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(label), sort_keys=True) + "\n")


def latest_by_item(labels: Iterable[Label]) -> dict[tuple[str, int, str], Label]:
    """The most recent label per (case, sample, dimension).

    The file is append-only, so a relabelled item appears twice and the later entry
    wins. Reading the file as a set of unique items instead would either double-count
    the item or take whichever copy happened to be first.
    """
    latest: dict[tuple[str, int, str], Label] = {}
    for label in labels:
        latest[(label.case_id, label.sample_index, label.dimension)] = label
    return latest


@dataclass(frozen=True, slots=True)
class PairingResult:
    """Judge/human pairs that are still valid, plus what was excluded and why."""

    pairs: list[tuple[bool, bool]]
    stale: list[str]
    unjudged: list[str]

    def report(self) -> str:
        lines = [f"{len(self.pairs)} usable pair(s)"]
        if self.stale:
            lines.append(
                f"{len(self.stale)} label(s) discarded — the answer changed since they were "
                f"made: {', '.join(sorted(self.stale)[:5])}"
                + (" ..." if len(self.stale) > 5 else "")
            )
        if self.unjudged:
            lines.append(f"{len(self.unjudged)} labelled item(s) the judge has not scored")
        return "\n".join(lines)


def pair_with_judge(
    labels: Iterable[Label],
    judged: dict[tuple[str, int], tuple[bool, str]],
    dimension: str,
) -> PairingResult:
    """Match human labels to judge verdicts, dropping any whose answer has changed.

    ``judged`` maps ``(case_id, sample_index)`` to ``(judge_passed, answer_text)``.
    The answer text is required rather than optional: without it there is no way to
    tell a label that still applies from one that describes deleted text, and the
    failure is invisible — the numbers come out looking fine.
    """
    pairs: list[tuple[bool, bool]] = []
    stale: list[str] = []
    unjudged: list[str] = []

    for (case_id, sample, labelled_dimension), label in latest_by_item(labels).items():
        if labelled_dimension != dimension:
            continue
        verdict = judged.get((case_id, sample))
        if verdict is None:
            unjudged.append(case_id)
            continue
        judge_passed, answer = verdict
        if answer_fingerprint(answer) != label.answer_sha256:
            stale.append(case_id)
            continue
        pairs.append((judge_passed, label.passed))

    return PairingResult(pairs=pairs, stale=stale, unjudged=unjudged)
