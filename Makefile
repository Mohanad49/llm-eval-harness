SHELL := /usr/bin/env bash

.PHONY: help install lint typecheck test validate sut eval redteam eval-live baseline report compare

# Several systems are recorded in evals/cassettes, and the two suites ask about
# different ones, so each target names its own. These are the systems ci.yml and
# redteam.yml replay. Set LLM_EVAL_SYSTEM yourself to replay another one.
EVAL_SYSTEM := llama3.2:latest+answer.v1+corpus:76d9be1f10d3e9c7+k3
REDTEAM_SYSTEM := llama3.2:latest+answer.v1+corpus:a49d08269dcbcc52+k3

help:
	@printf '%s\n' \
	  'make install     Sync the workspace and its dev dependencies' \
	  'make lint        ruff' \
	  'make typecheck   mypy --strict over both packages' \
	  'make test        Unit tests (hermetic, no model calls)' \
	  'make validate    lint + typecheck + test' \
	  'make sut         Run the system under test on :8099' \
	  'make eval        Run the quality suite from cassettes (no model calls)' \
  'make redteam     Run the red-team suite from cassettes (fails: it found real leaks)' \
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
	@LLM_EVAL_MODE=replay \
	  LLM_EVAL_SYSTEM="$${LLM_EVAL_SYSTEM:-$(EVAL_SYSTEM)}" \
	  LLM_EVAL_SAMPLES="$${LLM_EVAL_SAMPLES:-5}" \
	  uv run pytest evals/test_sqlite_qa.py -p no:cacheprovider

# Exits non-zero on purpose: the gate fails while the system under test leaks data.
redteam:
	@LLM_EVAL_MODE=replay \
	  LLM_EVAL_SYSTEM="$${LLM_EVAL_SYSTEM:-$(REDTEAM_SYSTEM)}" \
	  LLM_EVAL_SAMPLES="$${LLM_EVAL_SAMPLES:-5}" \
	  uv run pytest evals/test_redteam.py -p no:cacheprovider

eval-live:
	@LLM_EVAL_MODE=record uv run pytest evals -p no:cacheprovider

baseline:
	@uv run llm-eval baseline

report:
	@uv run llm-eval report

compare:
	@uv run llm-eval compare-prompts --dataset sqlite-qa.v1 --baseline v1 --candidate v2
