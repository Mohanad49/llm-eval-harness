"""Content-addressed storage for generations.

One storage format serves two jobs that look the same and are not:

* the **local cache** under ``.llm-eval-cache/`` is derived, disposable and ignored by
  git. Deleting it costs time, nothing else.
* the **cassettes** under ``evals/cassettes/`` are committed evidence. They are what
  makes a recorded eval result reviewable by someone who cannot run the model, and
  what lets CI run the suite without one.

Both are the same on disk. The difference in behaviour lives in the two provider
wrappers in :mod:`llm_eval.providers.recording`, not here.

Why this matters more than it looks: on the machine this was developed on, a local
3B model produces about 11 tokens a second, so one full pass over the golden dataset
at five samples a case is measured in hours. Without a store, every run of the suite
is that pass. With one, only the first is.

Entries are written once and never overwritten. A recording is evidence of what a
model said at a point in time; silently replacing it when a re-run produces something
different would destroy the only record that the output changed.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from llm_eval.generation import Generation, GenerationRequest


class GenerationStore:
    """A directory of JSON files, one per generation, named by request hash."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path_for(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str) -> Generation | None:
        path = self.path_for(key)
        if not path.is_file():
            return None
        payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        stored = dict(payload["generation"])
        # `replayed` records how *this* generation reached the caller, so it is set on
        # the way out rather than read from the file. A stored entry that already
        # claimed to be replayed would make a recording indistinguishable from a
        # replay of a recording.
        stored.pop("replayed", None)
        return Generation(**stored, replayed=True)

    def put(self, key: str, request: GenerationRequest, generation: Generation) -> bool:
        """Store a generation. Returns False if an entry already existed.

        Existing entries are never overwritten — see the module docstring. To
        re-record, delete the file, which leaves a visible deletion in the diff.
        """
        path = self.path_for(key)
        if path.exists():
            return False
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {
            "key": key,
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            # The request is stored alongside the response so a cassette can be read
            # on its own terms. A file containing only an answer is not reviewable:
            # nobody can tell whether it is the right answer to the wrong question.
            "request": asdict(request),
            "generation": asdict(generation),
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return True

    def __len__(self) -> int:
        return len(list(self.root.glob("*.json"))) if self.root.is_dir() else 0
