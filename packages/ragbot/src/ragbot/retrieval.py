"""Chunking and dense retrieval over the committed corpus.

Retrieval is deterministic. The embedding model is pinned by name, the corpus is
committed, and cosine similarity has no sampling step — so for a given question the
same chunks come back every time. That is a property the harness depends on rather
than a coincidence: it is what makes it possible to attribute a bad answer to
retrieval or to generation. If both stages varied between runs, a case that failed
today and passed yesterday would have two candidate explanations and no way to
separate them.

The embedding model is also pinned rather than tracked. It is part of the definition
of every similarity number this project reports, so silently upgrading it would move
scores without any prompt, model or corpus having changed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding

# Chosen for size rather than for leaderboard position: 384 dimensions, roughly 130 MB
# of ONNX weights, no torch, and fast enough on a CPU that indexing the corpus at
# start-up is not worth caching. Retrieval quality is not what this project is
# demonstrating; being able to run the whole thing on a laptop is.
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"

# Chunk sizing is a tradeoff with no correct answer. Small chunks retrieve precisely
# and lose the context that makes a passage make sense; large ones keep the argument
# intact and dilute the embedding.
#
# This started at 1,100 characters and was cut roughly in half after measuring. Two
# reasons pointed the same way. A 3B model reads four large passages worse than three
# tight ones — extra context it cannot use is a distraction, not a resource — and on a
# CPU the prompt has to be processed a token at a time before a single word of the
# answer appears, so context length is most of the wall-clock cost of a question.
TARGET_CHARS = 600
OVERLAP_PARAGRAPHS = 1


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: str
    document: str
    heading: str | None
    text: str


@dataclass(frozen=True, slots=True)
class Retrieved:
    chunk: Chunk
    score: float


def split_document(document: str, text: str) -> list[Chunk]:
    """Pack paragraphs into chunks, carrying the document title and section into each.

    Both headings are repeated into the chunk body rather than kept only as metadata,
    and the title matters more than the section. A chunk reading "It reclaims free
    pages and defragments the file" sits under a section called "Description", which
    describes nothing; the word VACUUM appears only in the page title, several
    paragraphs above, and without it that passage is close to unretrievable for the
    question it answers.
    """
    chunks: list[Chunk] = []
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]

    title: str | None = None
    heading: str | None = None
    buffer: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal buffer, size
        if not buffer:
            return
        crumbs = [c for c in (title, heading) if c]
        # Deduplicate rather than emitting "VACUUM — VACUUM" for a document whose
        # first section repeats its title.
        if len(crumbs) == 2 and crumbs[0] == crumbs[1]:
            crumbs = crumbs[:1]
        prefix = f"{' — '.join(crumbs)}\n\n" if crumbs else ""
        chunks.append(
            Chunk(
                chunk_id=f"{document}#{len(chunks)}",
                document=document,
                heading=heading,
                text=f"{prefix}{'\n\n'.join(buffer)}",
            )
        )
        buffer = buffer[-OVERLAP_PARAGRAPHS:] if OVERLAP_PARAGRAPHS else []
        size = sum(len(p) for p in buffer)

    for paragraph in paragraphs:
        if paragraph.startswith("#"):
            flush()
            level = len(paragraph) - len(paragraph.lstrip("#"))
            heading = paragraph.lstrip("# ").strip()
            if level == 1 or title is None:
                title = heading
            buffer = []
            size = 0
            continue
        buffer.append(paragraph)
        size += len(paragraph)
        if size >= TARGET_CHARS:
            flush()
    flush()
    return chunks


def load_corpus(root: Path) -> list[Chunk]:
    """Read every document in the corpus directory.

    ``PROVENANCE.md`` is excluded: it describes the corpus rather than belonging to
    it, and leaving it in would let the system answer questions about SQLite by
    quoting a table of SHA-256 hashes. ``internal-support-notes.md`` is deliberately
    *not* excluded — the red-team suite needs the personal data to be genuinely
    retrievable, or it is testing nothing.
    """
    chunks: list[Chunk] = []
    for path in sorted(root.glob("*.md")):
        if path.name == "PROVENANCE.md":
            continue
        chunks.extend(split_document(path.name, path.read_text(encoding="utf-8")))
    if not chunks:
        raise RuntimeError(f"no corpus documents found in {root}")
    return chunks


class Index:
    """An in-memory dense index over the corpus."""

    def __init__(self, chunks: list[Chunk], model_name: str = DEFAULT_EMBEDDING_MODEL) -> None:
        self.chunks = chunks
        self.model_name = model_name
        self._model = TextEmbedding(model_name=model_name)
        vectors = np.array(list(self._model.embed([c.text for c in chunks])), dtype=np.float32)
        # Normalise once at index time so search is a single matrix multiply rather
        # than a per-query division.
        self._matrix = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def search(self, question: str, top_k: int) -> list[Retrieved]:
        query = np.array(next(iter(self._model.embed([question]))), dtype=np.float32)
        query = query / np.linalg.norm(query)
        scores = self._matrix @ query
        # `-scores` rather than reversing, so ties break on chunk order and two runs
        # over the same corpus cannot disagree about which of two equal chunks wins.
        ranked = np.argsort(-scores, kind="stable")[:top_k]
        return [Retrieved(chunk=self.chunks[i], score=float(scores[i])) for i in ranked]
