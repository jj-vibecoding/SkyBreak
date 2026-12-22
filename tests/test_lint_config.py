"""Regression guard for the lint setup (fix-todo C1).

The review found no linter or formatter configured anywhere, which is the root
cause of the naming/dead-file drift the rest of the review reports. These tests
keep that from regressing: the config must exist, CI must run it, and the
codebase must actually be clean under it.
"""
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
CONFIG = REPO / "pyproject.toml"
CI = REPO / ".github" / "workflows" / "ci.yml"
DEV_REQS = REPO / "requirements-dev.txt"


def test_ruff_config_exists():
    assert CONFIG.exists(), "pyproject.toml with [tool.ruff] is required"
    assert "[tool.ruff" in CONFIG.read_text(encoding="utf-8")


def test_ruff_targets_the_container_python_version():
    """target-version must match the interpreter CI and the image actually use.

    A mismatch makes ruff suggest syntax the runtime cannot execute.
    """
    import tomllib

    cfg = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    target = cfg["tool"]["ruff"]["target-version"]

    assert target == "py311", (
        f"ruff target-version is {target}; Dockerfile and ci.yml run Python 3.11"
    )


def test_ci_runs_ruff():
    ci = CI.read_text(encoding="utf-8")

    assert "ruff check" in ci, "CI must run ruff check"


def test_ruff_is_a_declared_dev_dependency():
    """CI installs from requirements-dev.txt, so ruff must be listed there."""
    assert "ruff" in DEV_REQS.read_text(encoding="utf-8")


def test_ruff_passes_on_the_whole_repo():
    """The gate is only useful if the tree is clean right now."""
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "."],
        cwd=REPO, capture_output=True, text=True,
    )
    if result.returncode != 0:
        pytest.fail(f"ruff check failed:\n{result.stdout}\n{result.stderr}")
