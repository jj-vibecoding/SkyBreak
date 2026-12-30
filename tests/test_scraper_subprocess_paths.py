"""The scraper subprocess must resolve ``kayak_direct.py`` independently of the CWD.

``_run_kayak`` shells out to ``skybreak/kayak_direct.py`` as a *relative* path and
sets ``PYTHONPATH="."``, both of which only work when the CWD is the repo root.
Changing the CWD to the scratch directory (to keep the child out of the
read-only ``/app``) broke that: the child could not find its own script and
exited 2 for every airport.

These tests pin the invocation to absolute, CWD-independent paths.
"""
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

from skybreak import scraper_job

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "skybreak" / "kayak_direct.py"


@pytest.fixture()
def captured(tmp_path, monkeypatch):
    """Run ``_run_kayak`` with subprocess.run stubbed, capturing argv and kwargs."""
    scratch = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))
    seen = {}

    class _Result:
        returncode = 0

    def _fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return _Result()

    monkeypatch.setattr(scraper_job.subprocess, "run", _fake_run)
    return seen


@pytest.fixture()
def elsewhere(tmp_path, monkeypatch):
    """A CWD that is definitely not the repo root."""
    path = tmp_path / "elsewhere"
    path.mkdir()
    monkeypatch.chdir(path)
    return path


def test_the_scraper_script_exists_at_the_expected_path():
    """Guard the test's own assumption about the repo layout."""
    assert SCRIPT.is_file(), f"{SCRIPT} is missing"


def test_kayak_script_path_is_absolute(captured, elsewhere):
    """The child script must be addressed absolutely, not relative to the CWD."""
    scraper_job._run_kayak("FRA", "2027-01")

    script_arg = captured["cmd"][1]
    assert os.path.isabs(script_arg), (
        f"kayak_direct.py must be an absolute path, got {script_arg!r}"
    )
    assert pathlib.Path(script_arg).is_file()


def test_pythonpath_points_at_the_package_root_not_the_cwd(captured, elsewhere):
    """``PYTHONPATH`` must let the child import ``skybreak`` from anywhere."""
    scraper_job._run_kayak("FRA", "2027-01")

    pythonpath = captured["kwargs"]["env"]["PYTHONPATH"]
    assert pythonpath != ".", "PYTHONPATH='.' resolves against the child CWD"
    assert (pathlib.Path(pythonpath) / "skybreak").is_dir(), (
        f"PYTHONPATH={pythonpath!r} does not contain the skybreak package"
    )


def test_child_cwd_is_the_writable_scratch_dir(captured, tmp_path, monkeypatch):
    """The CWD stays the scratch dir; only the script path had to change."""
    scratch = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))

    scraper_job._run_kayak("FRA", "2027-01")

    assert captured["kwargs"]["cwd"] == str(scratch)


def test_the_child_can_open_the_script_it_is_given(captured, elsewhere):
    """The exact failure that shipped.

    argv[1] was the relative ``skybreak/kayak_direct.py``, so with
    ``cwd=<scratch>`` python looked for ``<scratch>/skybreak/kayak_direct.py``
    and exited 2 for every airport. Resolve the argv the way the child does.
    """
    scraper_job._run_kayak("FRA", "2027-01")

    cmd = captured["cmd"]
    cwd = captured["kwargs"]["cwd"]
    resolved = pathlib.Path(os.path.join(cwd, cmd[1]))
    assert resolved.is_file(), (
        f"the child cannot open {cmd[1]!r} from cwd {cwd!r}"
    )


def test_the_child_script_is_actually_runnable(captured, elsewhere):
    """Run the real interpreter against the resolved script path.

    ``--help`` makes argparse exit 0 without touching the network, so this
    proves the path resolves and the file is a runnable Python script.
    """
    if not shutil.which(sys.executable):
        pytest.skip("the interpreter is not available")

    scraper_job._run_kayak("FRA", "2027-01")

    cmd = captured["cmd"]
    cwd = captured["kwargs"]["cwd"]
    resolved = pathlib.Path(os.path.join(cwd, cmd[1]))
    proc = subprocess.run(
        [sys.executable, str(resolved), "--help"],
        capture_output=True, text=True, timeout=60,
        cwd=cwd, env=captured["kwargs"]["env"],
    )
    assert proc.returncode == 0, (
        f"the scraper script did not run: {proc.stderr.strip()[:400]}"
    )
