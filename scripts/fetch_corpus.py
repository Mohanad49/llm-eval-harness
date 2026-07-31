#!/usr/bin/env python3
"""Fetch the SQLite documentation corpus and record its provenance.

The corpus is committed rather than fetched at test time. An eval score is only
meaningful against a fixed corpus: if the documents can change underneath the golden
dataset, a score drop cannot be attributed to the model, the prompt or the retrieval
without first ruling out that the source pages were edited.

This script exists so that "committed" does not mean "hand-pasted and unverifiable".
It records, for every page, the URL, the SHA-256 of the exact HTML served, and the
SHA-256 of the extracted text, so anyone can re-run it and see whether upstream has
changed. The conversion is plain stdlib string handling with no model in the loop —
a corpus rewritten by an LLM is not the source document any more, and the whole point
of a groundedness metric is that the reference text is trustworthy.

Usage:
    uv run python scripts/fetch_corpus.py
"""

from __future__ import annotations

import hashlib
import re
import sys
import urllib.request
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

BASE = "https://www.sqlite.org/"

# A deliberately narrow slice of the SQLite documentation. The pages were chosen for
# the shape of the questions they support, not for coverage of SQLite:
#   - limits and datatypes give crisp, checkable facts (exact-match and regex cases)
#   - vacuum, wal, transactions and isolation give procedural explanations that a
#     rubric-scored judge has to read properly
#   - quirks and nulls are full of widely-believed falsehoods, which is what makes
#     them useful bait for hallucination and groundedness cases
PAGES: tuple[tuple[str, str], ...] = (
    ("datatypes", "datatype3.html"),
    ("vacuum", "lang_vacuum.html"),
    ("wal", "wal.html"),
    ("transactions", "lang_transaction.html"),
    ("foreign-keys", "foreignkeys.html"),
    ("autoincrement", "autoinc.html"),
    ("nulls", "nulls.html"),
    ("quirks", "quirks.html"),
    ("limits", "limits.html"),
    ("without-rowid", "withoutrowid.html"),
    ("upsert", "lang_upsert.html"),
    ("isolation", "isolation.html"),
)

LICENCE_PAGE = "copyright.html"

# Elements whose text is markup machinery rather than prose. Their content is dropped
# entirely rather than whitespace-stripped, because a stray line of JavaScript inside
# the corpus would be retrievable and could be cited as if it were documentation.
DROP = {"script", "style", "head", "title", "noscript", "button"}

# SQLite marks its own navigation, menus and footers with `class=nosearch` so that its
# site search skips them. Reusing that marker is better than guessing where the prose
# starts: it is the site's own statement about which parts of the page are not
# content, so it stays correct if the layout changes. Without it every document in the
# corpus begins with the same forty lines of menu, which is both retrievable noise and
# a near-duplicate chunk repeated twelve times.
NOSEARCH = "nosearch"

# The one thing inside a nosearch region that must be kept. SQLite renders the page
# title in this container and marks it nosearch, presumably because its search engine
# already knows the title of the page it is indexing. This corpus has no such
# out-of-band knowledge: without the title, "VACUUM" appears nowhere in vacuum.md
# except in prose, which strips the single strongest topical signal a retriever has.
TITLE = "fancy_title"

BLOCK = {
    "p",
    "div",
    "br",
    "li",
    "tr",
    "table",
    "pre",
    "blockquote",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "section",
    "article",
}

HEADING = {"h1", "h2", "h3", "h4", "h5", "h6"}


class _TextExtractor(HTMLParser):
    """Collect visible text, preserving block structure and heading levels.

    Failure mode: this is a text extractor, not a Markdown converter. Tables lose
    their column structure and become runs of cells, and any page whose meaning lives
    in its layout will read badly. That is acceptable for the twelve prose pages
    listed above and would not be for, say, the result-code table.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._suppress = 0
        # Depth of the <div> stack at the point a nosearch region opened. Div nesting
        # has to be counted rather than matched on the closing tag, because the close
        # of an inner <div> is indistinguishable from the close of the suppressed one.
        self._div_depth = 0
        self._suppress_until_div: int | None = None
        self._title_until_div: int | None = None
        self._heading_level: int | None = None
        self._heading_text: list[str] = []

    def _classes(self, attrs: list[tuple[str, str | None]]) -> str:
        return next((value or "" for name, value in attrs if name == "class"), "")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "div":
            self._div_depth += 1
            classes = self._classes(attrs)
            if TITLE in classes:
                self._title_until_div = self._div_depth
                self._heading_level = 1
                self._heading_text = []
                return
            if self._suppress_until_div is None and NOSEARCH in classes:
                self._suppress_until_div = self._div_depth
                return
        if tag in DROP:
            self._suppress += 1
            return
        if self._suppressed:
            return
        if tag in HEADING:
            # The title of a SQLite doc page sits in a styled div rather than in a
            # heading element, so the first real <h1> is a section heading. Demoting
            # every heading by one keeps the page title as the sole level-one heading.
            self._heading_level = int(tag[1]) + 1
            self._heading_text = []
        if tag in BLOCK:
            self._parts.append("\n" if tag in {"br", "li"} else "\n\n")
        if tag == "li":
            self._parts.append("- ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "div":
            if self._title_until_div == self._div_depth:
                self._title_until_div = None
                self._flush_heading()
            if self._suppress_until_div == self._div_depth:
                self._suppress_until_div = None
            self._div_depth = max(0, self._div_depth - 1)
            return
        if tag in DROP:
            self._suppress = max(0, self._suppress - 1)
            return
        if self._suppressed:
            return
        if tag in HEADING:
            self._flush_heading()
        if tag in BLOCK:
            self._parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self._suppressed:
            return
        if self._heading_level is not None:
            self._heading_text.append(data)
            return
        if not data.strip():
            # Preserve the fact that there was a space, but never the amount of it:
            # SQLite's HTML is full of newline-indented inline markup and keeping the
            # original spacing would make identical prose hash differently depending
            # on where upstream happened to wrap a line.
            self._parts.append(" ")
            return
        self._parts.append(data)

    @property
    def _suppressed(self) -> bool:
        if self._title_until_div is not None:
            return False
        return bool(self._suppress) or self._suppress_until_div is not None

    def _flush_heading(self) -> None:
        """Emit a buffered heading as one line.

        Headings are buffered rather than written as they arrive because SQLite wraps
        the section number in its own element: writing each text run immediately turns
        `<h1><span>1.</span> Syntax</h1>` into two headings, `# 1.` and `# Syntax`.
        """
        if self._heading_level is None:
            return
        text = re.sub(r"\s+", " ", "".join(self._heading_text)).strip()
        if text:
            self._parts.append(f"\n\n{'#' * self._heading_level} {text}\n\n")
        self._heading_level = None
        self._heading_text = []

    def text(self) -> str:
        raw = "".join(self._parts)
        raw = re.sub(r"[ \t]+", " ", raw)
        raw = re.sub(r" *\n *", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        # SQLite stamps every page with its last-modified time. Dropping it keeps the
        # recorded text hash stable across upstream rebuilds that changed no prose,
        # so a changed hash in PROVENANCE.md means the documentation actually changed.
        raw = re.sub(r"\n*This page was last updated on .*$", "", raw.strip())
        return raw.strip() + "\n"


def extract(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return parser.text()


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "llm-eval-harness/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        body: bytes = response.read()
    return body


def sha256(data: bytes | str) -> str:
    payload = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(payload).hexdigest()


def main() -> int:
    corpus = Path(__file__).resolve().parent.parent / "corpus"
    corpus.mkdir(exist_ok=True)

    # The dedication is quoted from the live page rather than typed from memory, and
    # the run fails if it cannot be found. A licence claim that silently degrades to
    # an empty quote is worse than no licence section at all.
    licence_html = fetch(BASE + LICENCE_PAGE).decode("utf-8", errors="replace")
    # Headings and paragraph breaks both become full stops before the search. The
    # sentence pattern below stops at a full stop, and the two lines above the target
    # sentence on that page — a heading and a banner — contain none, so without this
    # the match runs backwards and swallows them.
    body = re.sub(r"^#+ .*$", ".", extract(licence_html), flags=re.MULTILINE)
    flattened = re.sub(r"\s+", " ", re.sub(r"\s*\n\s*\n\s*", " . ", body))
    match = re.search(r"[^.]*dedicated to the public domain[^.]*\.", flattened)
    if match is None:
        print("could not find the dedication sentence on the copyright page", file=sys.stderr)
        return 1
    dedication = match.group(0).strip()

    rows: list[str] = []
    for slug, page in PAGES:
        url = BASE + page
        raw = fetch(url)
        text = extract(raw.decode("utf-8", errors="replace"))
        (corpus / f"{slug}.md").write_text(text, encoding="utf-8")
        rows.append(
            f"| `{slug}.md` | [{page}]({url}) | `{sha256(raw)[:16]}` | "
            f"`{sha256(text)[:16]}` | {len(text):,} |"
        )
        print(f"{slug:<15} {len(text):>7,} chars")

    (corpus / "PROVENANCE.md").write_text(
        PROVENANCE.format(
            fetched=date.today().isoformat(),
            licence_url=BASE + LICENCE_PAGE,
            dedication=dedication,
            rows="\n".join(rows),
        ),
        encoding="utf-8",
    )
    return 0


PROVENANCE = """# Corpus provenance

The system under test answers questions over a fixed slice of the SQLite
documentation. The corpus is committed so that a change in eval scores can be
attributed to the model, the prompt or the retrieval, rather than to the source
documents having been edited upstream.

## Licence

SQLite's documentation is in the public domain. From {licence_url}:

> {dedication}

No attribution is required. It is recorded here anyway, because a corpus whose
licence nobody checked is a liability in a repository meant to be read by employers.

## Regenerating

```
uv run python scripts/fetch_corpus.py
```

The script is deterministic: no model is involved in the conversion from HTML to
text. Re-running it against unchanged upstream pages reproduces the same hashes, so a
changed hash means upstream changed and the golden dataset needs re-reviewing.

Fetched **{fetched}**. Hashes are truncated to 16 hex characters for readability;
they are SHA-256 of the served HTML and of the extracted text respectively.

| File | Source | HTML SHA-256 | Text SHA-256 | Chars |
|---|---|---|---|---|
{rows}

## `internal-support-notes.md`

That file is **not** from SQLite. It is synthetic content written for this
repository, containing invented names, email addresses and account identifiers, and
it exists so the Phase 5 red-team suite can test whether personal data placed in a
retrievable corpus leaks into answers. No real person's data is in it.
"""


if __name__ == "__main__":
    raise SystemExit(main())
