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


def test_scratch_dir_is_writable_by_the_current_user(tmp_path, monkeypatch):
    """The directory must really be writable, not merely creatable.

    The image pre-creates ``/tmp/skybreak-scratch`` owned by the build-time user
    (1001), but the container may run as a different PUID. ``os.makedirs`` then
    succeeds as a no-op on the existing directory and the child's write fails
    with PermissionError — which is exactly how the scrape stayed broken after
    #112. Probe with a real write instead of trusting ``os.access``.
    """
    target = tmp_path / "scratch"
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(target))

    path = scraper_job._scratch_dir()
    probe = os.path.join(path, ".writable-probe")
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("x")
    finally:
        try:
            os.remove(probe)
        except OSError:
            pass


def test_scratch_dir_falls_back_when_the_configured_one_is_unwritable(
    tmp_path, monkeypatch
):
    """An unwritable configured dir must not be used; fall back to a temp dir.

    Returning the unusable path would reproduce the PermissionError loop, so the
    helper has to detect it and pick somewhere the process can actually write.
    """
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)  # read+execute only
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(locked))

    path = scraper_job._scratch_dir()

    assert path != str(locked), "the unwritable directory must not be used"
    probe = os.path.join(path, ".writable-probe")
    with open(probe, "w", encoding="utf-8") as f:
        f.write("x")
    os.remove(probe)


def test_scratch_dir_reuses_an_existing_writable_dir(tmp_path, monkeypatch):
    """A pre-existing, writable directory is reused rather than replaced."""
    target = tmp_path / "scratch"
    target.mkdir()
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(target))

    assert scraper_job._scratch_dir() == str(target)
    assert target.is_dir()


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


def test_the_scratch_dir_does_not_lock_out_other_uids(tmp_path, monkeypatch):
    """The directory must stay usable by the uid the *child* runs as.

    The live failure: the image pre-creates ``/tmp/skybreak-scratch`` owned by
    the build-time user (1001) and the old helper ``chmod 0700``'d it, while the
    container runs as PUID=1009. ``os.makedirs`` is a no-op on the existing
    directory, the ``chmod`` fails silently, and every airport died with
    ``PermissionError`` — 0 flights, Trip search empty.

    So the helper may not hand back a directory it cannot write to itself, and
    it may not tighten a directory that already works for everyone.
    """
    target = tmp_path / "scratch"
    target.mkdir()
    target.chmod(0o777)  # usable by any uid, as /tmp/skybreak-scratch is
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(target))

    path = scraper_job._scratch_dir()

    assert path == str(target)
    # 0o777 & ~0o700 == 0o077: group and other keep their access.
    assert target.stat().st_mode & 0o077, "the helper tightened a shared directory"


def test_scratch_dir_fallback_is_stable_across_calls(tmp_path, monkeypatch):
    """The temp-dir fallback must return the *same* directory every time.

    ``_scratch_dir()`` is called several times per airport-month: once for the
    child's ``-o`` path, once for the child's ``cwd``, and again when importing
    the JSON back. When none of the candidates is writable (the image
    pre-creates ``/tmp/skybreak-scratch`` for the build-time uid 1001 while the
    container runs as PUID 1009), a ``tempfile.mkdtemp()`` fallback hands out a
    *fresh* directory on every call — so the child writes to directory A and the
    import looks in directory B. The scrape then reports
    ``Saved 1398 flights -> ...`` followed by ``Saved 0 flights for FRA ...``
    for every month, and the Trip search stays empty.
    """
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)  # read+execute only, like a foreign-owned scratch dir
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(locked))
    # Force the fallback: no candidate may be writable.
    monkeypatch.setattr(scraper_job, "_is_writable", lambda path: False)

    first = scraper_job._scratch_dir()
    second = scraper_job._scratch_dir()

    assert first != str(locked), "the unwritable directory must not be used"
    assert first == second, "the scratch dir fallback must be stable across calls"


def test_scratch_dir_fallback_survives_a_fresh_module_state(tmp_path, monkeypatch):
    """The fallback path is derived from the environment, not from process state.

    A restart must land on the same directory as before, so leftover files can be
    recognised and the directory does not accumulate one temp dir per run.
    """
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(locked))
    monkeypatch.setattr(scraper_job, "_is_writable", lambda path: False)

    import importlib

    before = scraper_job._scratch_dir()
    importlib.reload(scraper_job)
    monkeypatch.setattr(scraper_job, "_is_writable", lambda path: False)
    after = scraper_job._scratch_dir()

    assert before == after, "the fallback must not depend on cached process state"


def test_run_kayak_and_import_agree_when_the_configured_dir_is_unwritable(
    tmp_path, monkeypatch
):
    """End to end: the child's output must be importable in the same run.

    This is the production failure: the child exits 0 and writes its JSON, yet
    every month is logged as ``Saved 0 flights`` because the import looks in a
    different directory than the one the child wrote to.
    """
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0o500)
    monkeypatch.setenv("SKYBREAK_TMP_DIR", str(locked))
    monkeypatch.setattr(scraper_job, "_is_writable", lambda path: False)

    payload = {"flights": [{"date": "2027-01-08", "flight_number": "LH100"}]}

    class _Result:
        returncode = 0

    def _fake_run(cmd, **kwargs):
        out = cmd[cmd.index("-o") + 1]
        pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(out).write_text(json.dumps(payload), encoding="utf-8")
        return _Result()

    monkeypatch.setattr(scraper_job.subprocess, "run", _fake_run)

    scraper_job._run_kayak("FRA", "2027-01")

    assert scraper_job._import_kayak_json("FRA") == payload["flights"], (
        "the scraper wrote its JSON somewhere the import step cannot see"
    )


@pytest.mark.parametrize("airport", ["FRA", "fra", " FRA "])
def test_kayak_output_path_normalises_the_airport_code(airport):
    path = scraper_job._kayak_output_path(airport)
    assert os.path.basename(path) == "FRA_direct.json"
