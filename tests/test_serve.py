"""What ``altero serve`` asks of uvicorn.

Streaming subscriptions and migration jobs live in one process's memory, so the
server runs one worker. Uvicorn took ``WEB_CONCURRENCY`` from the environment,
which hosting platforms often set, and silently started several.
"""

from pathlib import Path
from typing import Any

import pytest

from altero import cli
from altero.settings import Settings


def test_one_worker_whatever_the_environment_says(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import uvicorn

    started: dict[str, Any] = {}

    def run(app: str, **options: Any) -> None:
        started.update(uvicorn.Config(app, **options).__dict__)

    monkeypatch.setenv("WEB_CONCURRENCY", "4")
    monkeypatch.setattr(uvicorn, "run", run)

    cli._serve(Settings(database_url="sqlite+aiosqlite://", storage_path=tmp_path))

    assert started["workers"] == 1
    # Under the ten seconds Docker gives a container before killing it.
    assert 0 < started["timeout_graceful_shutdown"] < 10
