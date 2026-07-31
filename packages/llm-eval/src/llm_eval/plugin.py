"""The pytest plugin: settings, the system under test, and eval-case collection.

Registered as a ``pytest11`` entry point, so installing this package is enough to get
the fixtures. An eval suite in another repository does not have to copy a conftest.

This module currently provides configuration only; the dataset fixtures and the
``eval_case`` collection hook are added with the golden dataset.
"""

from __future__ import annotations

import pytest

from llm_eval.config import Mode, Settings, load_settings


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--llm-eval-mode",
        choices=("replay", "record", "live"),
        default=None,
        help=(
            "replay recorded generations (default), record new ones, "
            "or call the system under test without recording"
        ),
    )


@pytest.fixture(scope="session")
def settings(request: pytest.FixtureRequest) -> Settings:
    """Run settings, with the command line overriding the environment.

    The precedence is deliberate. The environment is how CI and the Makefile pin a
    mode for a whole run; the flag is how a person overrides it for one invocation,
    and a person typing an explicit flag should not be silently outvoted by a variable
    they have forgotten is exported.
    """
    resolved = load_settings()
    override = request.config.getoption("--llm-eval-mode")
    if override is not None:
        mode: Mode = override
        resolved = resolved.model_copy(update={"mode": mode})
    return resolved
