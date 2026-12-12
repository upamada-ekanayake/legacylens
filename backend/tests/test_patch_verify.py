"""V4 Cycle Breaker verification: apply the patch in a temp dir, re-parse, re-check the cycle.

Static check only: a runtime error the parsers cannot see is not caught.
"""

import difflib
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import patch_verify
from app.main import app
from app.patch_verify import verify_patch

client = TestClient(app)

A = "from b import helper\n\n\ndef run():\n    return helper()\n"
B = "from a import run\n\n\ndef helper():\n    return 1\n"

A_FIXED = "from c import helper\n\n\ndef run():\n    return helper()\n"
B_FIXED = "from c import helper\n\n\ndef make():\n    return helper()\n"
C_NEW = "def helper():\n    return 1\n"

CYCLE = ["a.py", "b.py"]


def _edits(pairs: list[tuple[str, str, str]]) -> str:
    """A unified diff git accepts: (path, before, after), empty before = a new file."""
    chunks: list[str] = []
    for path, before, after in pairs:
        from_file = f"a/{path}" if before else "/dev/null"
        to_file = f"b/{path}" if after else "/dev/null"
        diff = difflib.unified_diff(before.splitlines(True), after.splitlines(True), from_file, to_file)
        chunks.append("".join(diff))
    return "".join(chunks)


def _good_patch() -> str:
    return _edits([("a.py", A, A_FIXED), ("b.py", B, B_FIXED), ("c.py", "", C_NEW)])


def test_valid_patch_is_verified() -> None:
    result = verify_patch({"a.py": A, "b.py": B}, _good_patch(), CYCLE)
    assert result.verified is True, result.message
    assert result.applied_files == ["a.py", "b.py"]
    assert result.new_files == ["c.py"]
    assert result.remaining_cycle == []
    assert "Cycle broken" in result.message


def test_rename_without_updating_the_import_is_not_verified() -> None:
    """b.py is renamed to b2.py and a.py still imports b: the check must catch it."""
    patch = _edits([("b.py", B, ""), ("b2.py", "", B)])
    result = verify_patch({"a.py": A, "b.py": B}, patch, CYCLE)
    assert result.verified is False
    assert result.remaining_cycle == ["a.py", "b.py"]
    assert "still imports" in result.message


def test_patch_that_leaves_the_cycle_in_place_is_not_verified() -> None:
    patch = _edits([("a.py", A, "# note\n" + A)])
    result = verify_patch({"a.py": A, "b.py": B}, patch, CYCLE)
    assert result.verified is False
    assert sorted(result.remaining_cycle) == CYCLE
    assert "cycle still includes" in result.message


def test_rejected_patch_reports_the_git_error() -> None:
    result = verify_patch({"a.py": A}, "this is not a diff\n", CYCLE)
    assert result.verified is False
    assert "git apply rejected" in result.message


def test_unsafe_paths_are_refused() -> None:
    result = verify_patch({"../secret.py": "x = 1\n"}, _edits([("../secret.py", "", "x = 2\n")]), [])
    assert result.verified is False
    assert "unsafe path" in result.message


def test_temp_directory_is_removed_after_success(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[str] = []
    real = tempfile.TemporaryDirectory

    class Recording:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003 - mimic the stdlib signature
            self._inner = real(*args, **kwargs)

        def __enter__(self) -> str:
            path = self._inner.__enter__()
            created.append(path)
            return path

        def __exit__(self, *args):  # noqa: ANN002 - mimic the stdlib signature
            return self._inner.__exit__(*args)

    monkeypatch.setattr(patch_verify.tempfile, "TemporaryDirectory", Recording)
    result = verify_patch({"a.py": A, "b.py": B}, _good_patch(), CYCLE)
    assert result.verified is True
    assert created and not Path(created[0]).exists()


def test_temp_directory_is_removed_when_reparsing_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[str] = []
    real = tempfile.TemporaryDirectory

    class Recording:
        def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
            self._inner = real(*args, **kwargs)

        def __enter__(self) -> str:
            path = self._inner.__enter__()
            created.append(path)
            return path

        def __exit__(self, *args):  # noqa: ANN002
            return self._inner.__exit__(*args)

    def boom(path: str, source: str):  # noqa: ARG001, ANN201 - test double
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(patch_verify.tempfile, "TemporaryDirectory", Recording)
    monkeypatch.setattr(patch_verify, "analyze_file", boom)
    result = verify_patch({"a.py": A, "b.py": B}, _good_patch(), CYCLE)
    assert result.verified is False
    assert "unverified" in result.message or "could not finish" in result.message
    assert created and not Path(created[0]).exists()


def test_endpoint_returns_the_verification() -> None:
    response = client.post(
        "/api/verify-patch",
        json={"sources": {"a.py": A, "b.py": B}, "patch": _good_patch(), "cycle_nodes": CYCLE},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verified"] is True
    assert body["applied_files"] == ["a.py", "b.py"]
    assert body["new_files"] == ["c.py"]


def test_endpoint_survives_a_broken_patch() -> None:
    response = client.post(
        "/api/verify-patch",
        json={"sources": {"a.py": A}, "patch": "@@ nonsense @@\n", "cycle_nodes": ["a.py"]},
    )
    assert response.status_code == 200
    assert response.json()["verified"] is False
