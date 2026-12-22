"""Regression tests for the container start command.

``docker-compose.yml.example`` used ``flask --app skybreak/app run``, which
imports the module without executing its ``__main__`` block. The price and
refresh schedulers are started there, so they never ran — the app served pages
but never fetched anything.
"""
import json
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parent.parent
COMPOSE = REPO / "docker-compose.yml.example"
DOCKERFILE = REPO / "Dockerfile"


def _compose_text():
    return COMPOSE.read_text(encoding="utf-8")


def _compose_command():
    """The value of the compose 'command:' key, ignoring comments."""
    for line in _compose_text().splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if stripped.startswith("command:"):
            return stripped.split(":", 1)[1].strip()
    raise AssertionError("no command: key found in docker-compose.yml.example")


def _dockerfile_cmd():
    """The Dockerfile CMD as a single command string."""
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    match = re.search(r"^CMD\s+(.+)$", dockerfile, re.M)
    parts = json.loads(match.group(1))
    return " ".join(parts)


def test_compose_does_not_use_flask_app_runner():
    """The known-broken command must not come back."""
    assert "flask --app" not in _compose_command()


def test_compose_command_matches_dockerfile_cmd():
    """Both entry points must start the app the same way."""
    assert _compose_command() == _dockerfile_cmd()


def test_compose_command_starts_module_main():
    """The command must run skybreak.app as __main__ so schedulers start."""
    assert _compose_command() == "python -m skybreak.app"


def test_compose_file_ends_with_newline():
    """POSIX text files should end with a newline."""
    assert _compose_text().endswith("\n")


def test_schedulers_are_started_in_main_block():
    """Guards the assumption the compose fix depends on."""
    source = (REPO / "skybreak" / "app.py").read_text(encoding="utf-8")
    main_block = source.split('if __name__ == "__main__":', 1)[1]

    assert "start_price_scheduler()" in main_block
    assert "start_refresh_scheduler()" in main_block
