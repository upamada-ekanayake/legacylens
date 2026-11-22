from collections.abc import Iterator

import pytest

from app import agent_engine, github_fetcher


@pytest.fixture(autouse=True)
def _isolate_caches() -> Iterator[None]:
    """Each test starts with empty analysis and answer caches."""
    github_fetcher.clear_cache()
    agent_engine.clear_answer_cache()
    yield
    github_fetcher.clear_cache()
    agent_engine.clear_answer_cache()
