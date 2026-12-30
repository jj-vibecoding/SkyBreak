"""The kayak scraper must not write its scratch JSON into the working directory.

``kayak_direct.py`` defaults its output to ``<IATA>_direct.json`` relative to the
current working directory, which is ``/app`` in the container. Since the
unprivileged-container change (#111) ``/app`` is owned by the build-time user and
the app runs as PUID/PGID, so that write fails with ``PermissionError``. The
subprocess then exits non-zero, ``_import_kayak_json`` finds no file, and the
refresh scrape silently saves 0 flights for every airport — which empties the
Trip search, because ``/api/turnarounds`` only ever looks at future departures.

These tests pin the scratch file to a directory the app can actually write to.
"""
import json
import os
import pathlib
import stat

import pytest

from skybreak import scraper_job


def test_scratch_dir_helper_returns_a_writable_directory(tmp_path, monkeypatch):
    """The helper honours an explicit override and creates the directory."""
    target = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(target))

    path = scraper_job._scratch_dir()

    assert pathlib.Path(path) == target
    assert pathlib.Path(path).is_dir(), "the scratch directory must exist"


def test_scratch_dir_defaults_to_a_temp_directory(monkeypatch):
    """Without an override the scratch dir is a temp dir, never the CWD."""
    monkeypatch.delenv("SKYBREAK_TMP_DIR", raising=False)

    path = scraper_job._scratch_dir()

    assert pathlib.Path(path).is_dir()
    assert os.access(path, os.W_OK), "the default scratch dir must be writable"
    # The regression: /app is the container CWD and is not writable by PUID/PGID.
    assert str(pathlib.Path(path).resolve()) != str(pathlib.Path.cwd().resolve())


def test_kayak_output_path_is_inside_the_scratch_dir():
    """The subprocess is told where to write, instead of using its default."""
    path = scraper_job._kayak_output_path("fra")

    assert path == os.path.join(scraper_job._scratch_dir(), "FRA_direct.json")
    assert os.path.dirname(path) == scraper_job._scratch_dir()
    assert os.path.basename(path) == "FRA_direct.json"


def test_run_kayak_passes_an_explicit_output_path(tmp_path, monkeypatch):
    """``_run_kayak`` must hand ``-o`` to kayak_direct.py.

    Without ``-o`` the child writes next to the CWD, which is exactly the
    failure that emptied the flight table.
    """
    scratch = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))

    captured = {}

    class _Result:
        returncode = 0

    def _fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        # Emulate the child honouring -o so the import step can find the file.
        out = cmd[cmd.index("-o") + 1]
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(out).write_text(json.dumps({"flights": []}), encoding="utf-8")
        return _Result()

    monkeypatch.setattr(scraper_job.subprocess, "run", _fake_run)

    scraper_job._run_kayak("FRA", "2027-01")

    cmd = captured["cmd"]
    assert "-o" in cmd, "kayak_direct.py must be given an explicit output path"
    out = cmd[cmd.index("-o") + 1]
    assert os.path.dirname(out) == str(scratch)


def test_run_kayak_runs_in_a_writable_cwd(tmp_path, monkeypatch):
    """The child's CWD must be writable too (it imports and may write logs)."""
    scratch = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))

    captured = {}

    class _Result:
        returncode = 0

    def _fake_run(cmd, **kwargs):
        captured["cwd"] = kwargs.get("cwd")
        return _Result()

    monkeypatch.setattr(scraper_job.subprocess, "run", _fake_run)

    scraper_job._run_kayak("FRA", "2027-01")

    cwd = captured["cwd"]
    assert cwd, "the subprocess must be given an explicit writable cwd"
    assert os.access(cwd, os.W_OK)


def test_import_kayak_json_reads_the_scratch_dir_file(tmp_path, monkeypatch):
    """``_import_kayak_json`` reads back the path ``_run_kayak`` wrote."""
    scratch = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))
    scratch.mkdir(parents=True)

    payload = {"flights": [{"date": "2027-01-08", "flight_number": "LH100"}]}
    (scratch / "FRA_direct.json").write_text(json.dumps(payload), encoding="utf-8")

    assert scraper_job._import_kayak_json("fra") == payload["flights"]


def test_import_kayak_json_ignores_a_stale_file_in_the_cwd(tmp_path, monkeypatch):
    """A leftover ``<IATA>_direct.json`` in the CWD must not be picked up.

    Older runs wrote the scratch file into the working directory; reading it
    back would resurrect stale flights instead of the freshly scraped ones.
    """
    scratch = tmp_path / "scratch"
    cwd = tmp_path / "cwd"
    scratch.mkdir()
    cwd.mkdir()
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))
    monkeypatch.chdir(cwd)

    (cwd / "FRA_direct.json").write_text(
        json.dumps({"flights": [{"date": "1999-01-01"}]}), encoding="utf-8"
    )

    assert scraper_job._import_kayak_json("FRA") == []


def test_scratch_dir_is_not_world_readable(tmp_path, monkeypatch):
    """The scratch dir may hold scraped schedule data; keep it owner-only."""
    target = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(target))

    path = scraper_job._scratch_dir()

    mode = stat.S_IMODE(os.stat(path).st_mode)
    assert not mode & stat.S_IRGRP and not mode & stat.S_IROTH, oct(mode)


def test_scratch_files_are_removed_after_a_run(tmp_path, monkeypatch):
    """A run leaves no scratch file behind, even when the child wrote one."""
    scratch = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(scratch))

    class _Result:
        returncode = 0

    def _fake_run(cmd, **kwargs):
        out = cmd[cmd.index("-o") + 1]
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(out).write_text(json.dumps({"flights": []}), encoding="utf-8")
        return _Result()

    monkeypatch.setattr(scraper_job.subprocess, "run", _fake_run)

    scraper_job._run_kayak("FRA", "2027-01")
    scraper_job._import_kayak_json("FRA")

    assert list(scratch.glob("*_direct.json")) == [], "scratch file was not cleaned up"


@pytest.mark.parametrize("airport", ["FRA", "fra", " FRA "])
def test_kayak_output_path_normalises_the_airport_code(airport):
    path = scraper_job._kayak_output_path(airport)
    assert os.path.basename(path) == "FRA_direct.json"
