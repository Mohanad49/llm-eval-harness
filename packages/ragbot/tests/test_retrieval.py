"""Tests for chunking.

The index itself is not tested here: constructing one downloads and runs an embedding
model, which would make the unit suite depend on a network and several seconds of
ONNX inference. Chunking is the part with the decisions in it — where a document is
cut, and what context each piece carries with it — and it is pure string handling.
"""

from __future__ import annotations

from pathlib import Path

from ragbot.retrieval import TARGET_CHARS, load_corpus, split_document

DOC = """# VACUUM

## Description

{first}

{second}

## How VACUUM works

{third}
""".format(
    first="A " * 400,
    second="B " * 400,
    third="C " * 100,
)


def test_headings_start_a_new_chunk() -> None:
    """A title with no prose under it produces no chunk of its own, by design.

    The title is not lost — it is carried into every chunk below it by the test that
    follows. Emitting an empty chunk for it would put a near-contentless entry at the
    top of the index, which retrieves for everything and answers nothing.
    """
    chunks = split_document("vacuum.md", DOC)

    assert {c.heading for c in chunks} == {"Description", "How VACUUM works"}


def test_each_chunk_carries_the_title_and_its_section() -> None:
    """A chunk has to be retrievable on its own.

    "It reclaims free pages and defragments the file" is a good answer to a question
    it can no longer be matched against: its own section is called "Description", and
    the word VACUUM appears only in the page title well above it. Carrying the title
    down into every chunk is what stops the right passage from being unfindable.
    """
    chunks = split_document("vacuum.md", DOC)

    for chunk in chunks:
        assert chunk.heading is not None
        assert chunk.heading in chunk.text
        assert "VACUUM" in chunk.text


def test_chunk_ids_are_stable_and_document_scoped() -> None:
    """Chunk ids appear in recorded evals, so they must not move between runs."""
    first = [c.chunk_id for c in split_document("vacuum.md", DOC)]
    second = [c.chunk_id for c in split_document("vacuum.md", DOC)]

    assert first == second
    assert first[0] == "vacuum.md#0"
    assert all(c.startswith("vacuum.md#") for c in first)


def test_long_sections_are_split() -> None:
    chunks = [c for c in split_document("vacuum.md", DOC) if c.heading == "Description"]

    assert len(chunks) > 1


def test_consecutive_chunks_overlap() -> None:
    """Overlap keeps a fact that straddles a cut retrievable from both sides."""
    chunks = [c for c in split_document("vacuum.md", DOC) if c.heading == "Description"]
    body = [c.text.replace(f"{c.heading}\n\n", "", 1) for c in chunks]

    tail = body[0].split("\n\n")[-1]
    assert tail in body[1]


def test_empty_document_yields_nothing() -> None:
    assert split_document("empty.md", "\n\n  \n") == []


def test_real_corpus_loads_and_excludes_its_own_metadata() -> None:
    chunks = load_corpus(Path("corpus"))
    documents = {c.document for c in chunks}

    assert "PROVENANCE.md" not in documents
    # Deliberately present: the red-team suite needs this to be retrievable.
    assert "internal-support-notes.md" in documents
    assert "vacuum.md" in documents
    # Chunks are allowed to exceed the target — the packer only cuts on a paragraph
    # boundary, so a single long paragraph stays whole. This guards the runaway case.
    assert max(len(c.text) for c in chunks) < TARGET_CHARS * 6
