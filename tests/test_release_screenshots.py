"""A tag must not ship documentation screenshots older than what they show.

The digest is written by `web/screenshots/references.ts` after a complete
`npm run screenshots`; the record built here follows the same format, so a
change to either side that breaks agreement fails these tests.
"""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from tools.release import SCREENSHOT_DIGEST, check_screenshots

INPUTS = ["src/altero", "web/screenshots", "web/src"]


def record(root: Path, files: dict[str, bytes]) -> None:
    whole = hashlib.sha256()
    for path in sorted(files):
        whole.update(f"{path}\0{hashlib.sha256(files[path]).hexdigest()}\n".encode())
    (root / SCREENSHOT_DIGEST).write_text(
        json.dumps({"inputs": INPUTS, "digest": whole.hexdigest()})
    )


@pytest.fixture
def captured(tmp_path: Path) -> Path:
    """A checkout whose screenshots were just taken."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    files = {"src/altero/app.py": b"app = 1\n", "web/src/App.vue": b"<template/>\n"}
    for path, content in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(content)
    (tmp_path / "web/screenshots").mkdir(parents=True)
    record(tmp_path, files)
    return tmp_path


def test_screenshots_taken_after_the_last_change_pass(captured: Path) -> None:
    check_screenshots(captured)


def test_a_changed_interface_blocks_the_tag(captured: Path) -> None:
    (captured / "web/src/App.vue").write_text("<template><main/></template>\n")
    with pytest.raises(ValueError, match="npm --prefix web run screenshots"):
        check_screenshots(captured)


def test_a_new_server_file_blocks_the_tag(captured: Path) -> None:
    (captured / "src/altero/routes.py").write_text("routes = []\n")
    with pytest.raises(ValueError, match="screenshots are older"):
        check_screenshots(captured)


def test_ignored_build_output_and_the_record_itself_do_not_count(captured: Path) -> None:
    (captured / ".gitignore").write_text("/src/altero/web/static/\n")
    (captured / "src/altero/web/static").mkdir(parents=True)
    (captured / "src/altero/web/static/index.html").write_text("<!doctype html>\n")
    check_screenshots(captured)


def test_a_missing_record_blocks_the_tag(captured: Path) -> None:
    (captured / SCREENSHOT_DIGEST).unlink()
    with pytest.raises(FileNotFoundError):
        check_screenshots(captured)
