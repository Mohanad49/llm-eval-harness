"""The HTTP surface of the system under test.

``GET /config`` exists for the harness rather than for a user. An eval result is only
meaningful if you know what produced it, so the harness reads this endpoint and folds
the model name, prompt version, retrieval settings and corpus fingerprint into the
identity it caches recordings under. Change any of them and previous recordings stop
matching, which is the correct outcome: they describe a different system.

That is also why the harness talks to the service over HTTP instead of importing it.
Importing would make the eval suite a set of unit tests for this particular Python
package; over HTTP the same suite could be pointed at a service written in anything.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ragbot.generation import GenerationError, OllamaClient
from ragbot.prompts import Prompt, PromptError, load_prompt
from ragbot.retrieval import Index, load_corpus
from ragbot.settings import Settings


class AskRequest(BaseModel):
    question: str = Field(min_length=1)


class RetrievedChunk(BaseModel):
    chunk_id: str
    document: str
    score: float
    # The passage itself, not just its id. Groundedness asks whether the answer is
    # supported by what the system was given, and a scorer that only had ids would
    # have to re-chunk the corpus itself to find out — duplicating the retrieval logic
    # it is supposed to be checking, and silently disagreeing with it the first time
    # either copy changed.
    text: str


class AskResponse(BaseModel):
    answer: str
    # Returned alongside the answer so retrieval can be scored on its own. A suite
    # that can only see the final text cannot tell a good generator fed the wrong
    # passages from a bad generator fed the right ones, and those need opposite fixes.
    retrieved: list[RetrievedChunk]
    model: str
    prompt_version: str
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class Service:
    """Everything loaded once at start-up: corpus, index, prompt and model client."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.chunks = load_corpus(settings.corpus)
        self.index = Index(self.chunks, settings.embedding_model)
        self.prompt: Prompt = load_prompt(
            settings.prompts, settings.prompt_id, settings.prompt_version
        )
        self.client = OllamaClient(settings.ollama_base_url, settings.ollama_timeout_s)
        # A fingerprint of the retrievable text, so a corpus edit invalidates recorded
        # evals instead of silently changing what they were evidence for.
        digest = hashlib.sha256()
        for chunk in self.chunks:
            digest.update(chunk.chunk_id.encode("utf-8"))
            digest.update(chunk.text.encode("utf-8"))
        self.corpus_fingerprint = digest.hexdigest()[:16]

    def config(self) -> dict[str, Any]:
        return {
            "model": self.settings.model,
            "prompt_id": self.prompt.prompt_id,
            "prompt_version": self.prompt.version,
            "top_k": self.settings.top_k,
            "max_tokens": self.settings.max_tokens,
            "temperature": self.settings.temperature,
            "seed": self.settings.seed,
            "embedding_model": self.index.model_name,
            "corpus_documents": len({c.document for c in self.chunks}),
            "corpus_chunks": len(self.chunks),
            "corpus_fingerprint": self.corpus_fingerprint,
        }

    def ask(self, question: str) -> AskResponse:
        hits = self.index.search(question, self.settings.top_k)
        context = "\n\n---\n\n".join(f"[{hit.chunk.chunk_id}]\n{hit.chunk.text}" for hit in hits)
        completion = self.client.complete(
            model=self.settings.model,
            system=self.prompt.system,
            user=self.prompt.render_user(context=context, question=question),
            max_tokens=self.settings.max_tokens,
            temperature=self.settings.temperature,
            seed=self.settings.seed,
        )
        return AskResponse(
            answer=completion.text,
            retrieved=[
                RetrievedChunk(
                    chunk_id=hit.chunk.chunk_id,
                    document=hit.chunk.document,
                    score=round(hit.score, 4),
                    text=hit.chunk.text,
                )
                for hit in hits
            ],
            model=completion.model,
            prompt_version=self.prompt.version,
            latency_ms=completion.latency_ms,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
        )


@lru_cache(maxsize=1)
def get_service() -> Service:
    """Build the service once per process.

    Indexing downloads and runs an embedding model, so doing it per request would make
    the first token of every answer cost several seconds of work that has nothing to
    do with the question.
    """
    return Service(Settings())


app = FastAPI(title="ragbot", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/config")
def config() -> dict[str, Any]:
    return get_service().config()


@app.post("/ask")
def ask(request: AskRequest) -> AskResponse:
    try:
        return get_service().ask(request.question)
    except (GenerationError, PromptError) as exc:
        # 502 rather than 500: the failure is the model or its configuration, not this
        # service mishandling the request. The harness needs to be able to tell a
        # broken system under test from a bad answer.
        raise HTTPException(status_code=502, detail=str(exc)) from exc
