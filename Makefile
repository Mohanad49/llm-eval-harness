SHELL := /usr/bin/env bash

.PHONY: help install lint typecheck test validate sut eval eval-live

help:
	@printf '%s\n' \
	  'make install     Sync the workspace and its dev dependencies' \
	  'make lint        ruff' \
	  'make typecheck   mypy --strict over both packages' \
	  'make test        Unit tests (hermetic, no model calls)' \
	  'make validate    lint + typecheck + test' \
	  'make sut         Run the system under test on :8099' \
	  'make eval        Run the eval suite from cassettes (no model calls)' \
	  'make eval-live   Run the eval suite against a live model and record cassettes' \
	  'make baseline    Compare the last run against the committed baseline' \
	  'make compare     Diff prompt v1 against v2 on quality and cost' \
	  'make report      Build the self-contained HTML report'

install:
	@uv sync --all-extras

lint:
	@uv run ruff check .
	@uv run ruff format --check .

typecheck:
	@uv run mypy --strict packages/llm-eval/src
	@uv run mypy --strict packages/ragbot/src

test:
	@uv run pytest

validate: lint typecheck test

sut:
	@uv run uvicorn ragbot.app:app --host 127.0.0.1 --port 8099

# The default eval run replays recorded generations. On this hardware a live run of
# the full dataset takes minutes to hours, so making replay the default is what keeps
# the suite runnable during development and in CI.
eval:
	@LLM_EVAL_MODE=replay uv run pytest evals -p no:cacheprovider

eval-live:
	@LLM_EVAL_MODE=record uv run pytest evals -p no:cacheprovider

baseline:
	@uv run llm-eval baseline

report:
	@uv run llm-eval report

compare:
	@uv run llm-eval compare-prompts --dataset sqlite-qa.v1 --baseline v1 --candidate v2
