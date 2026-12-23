"""Regression tests for the configurable container uid/gid (PUID/PGID).

The unprivileged-container change (O4) created a fixed ``skybreak`` user with
uid/gid 1001 and pinned it with ``USER``. Hosts that already run their services
under a different id then cannot use the ``/data`` mount without chowning it by
hand — which is exactly how the read-only-DB quote crash happened.

Docker's ``USER`` directive is resolved at build time, so a configurable
identity has to be applied at runtime. An entrypoint script drops privileges to
``PUID:PGID`` before exec'ing the app; the defaults keep 1001:1001 so existing
deployments are unaffected.
"""
import pathlib
import re
import subprocess

REPO = pathlib.Path(__file__).resolve().parent.parent
DOCKERFILE = REPO / "Dockerfile"
ENTRYPOINT = REPO / "docker" / "entrypoint.sh"
README = REPO / "README.md"
COMPOSE_FILES = [REPO / "docker-compose.yml", REPO / "docker-compose.yml.example"]


def _dockerfile():
    return DOCKERFILE.read_text(encoding="utf-8")


def _entrypoint():
    return ENTRYPOINT.read_text(encoding="utf-8")


def _env_default(name):
    """The build-time default for an ENV variable, on a single or combined line."""
    for line in _dockerfile().splitlines():
        stripped = line.strip()
        if not stripped.startswith("ENV"):
            continue
        match = re.search(rf"(?:^|\s){name}=(\S+)", stripped)
        if match:
            return match.group(1)
    raise AssertionError(f"no ENV {name} declared in the Dockerfile")


def _compose_ports(path):
    text = path.read_text(encoding="utf-8")
    match = re.search(r"ports:\s*\[(.*?)\]", text, re.S)
    assert match, f"no ports: entry in {path.name}"
    return [p.strip().strip("\"'") for p in match.group(1).split(",") if p.strip()]


# --- entrypoint script -----------------------------------------------------


def test_entrypoint_script_exists():
    assert ENTRYPOINT.is_file(), "a runtime entrypoint is required to apply PUID/PGID"


def test_entrypoint_is_executable():
    assert ENTRYPOINT.stat().st_mode & 0o111, "entrypoint.sh must be executable"


def test_entrypoint_has_valid_shell_syntax():
    """A typo in the entrypoint bricks every container start."""
    result = subprocess.run(["sh", "-n", str(ENTRYPOINT)], capture_output=True, text=True)

    assert result.returncode == 0, f"sh -n failed: {result.stderr}"


def test_entrypoint_drops_to_puid_pgid():
    """The whole point: the app must run as the configured id, not as root."""
    script = _entrypoint()

    assert "setpriv" in script, "python:3.11-slim ships setpriv; use it to drop privileges"
    assert "--reuid" in script and "--regid" in script
    assert "$PUID" in script and "$PGID" in script


def test_entrypoint_defaults_match_dockerfile():
    """The script must not silently override the documented defaults."""
    script = _entrypoint()

    assert f'PUID="${{PUID:-{_env_default("PUID")}}}"' in script
    assert f'PGID="${{PGID:-{_env_default("PGID")}}}"' in script


def test_entrypoint_skips_drop_when_already_unprivileged():
    """setpriv fails for a non-root start (e.g. compose `user:`), so guard it."""
    script = _entrypoint()

    assert "id -u" in script
    assert 'exec "$@"' in script, "a non-root start must still exec the app"


# --- Dockerfile ------------------------------------------------------------


def test_dockerfile_declares_puid_pgid():
    assert _env_default("PUID").isdigit()
    assert _env_default("PGID").isdigit()


def test_dockerfile_defaults_preserve_previous_identity():
    """O4 shipped uid/gid 1001; the defaults must not change existing deploys."""
    dockerfile = _dockerfile()

    assert _env_default("PUID") == "1001"
    assert _env_default("PGID") == "1001"
    # The build-time owner of /data has to match the default runtime id, or a
    # default run cannot write to a fresh mount.
    assert '--uid "$PUID"' in dockerfile
    assert '--gid "$PGID"' in dockerfile


def test_dockerfile_wires_the_entrypoint():
    dockerfile = _dockerfile()

    assert re.search(r"^ENTRYPOINT\s+.*entrypoint\.sh", dockerfile, re.M), \
        "the Dockerfile must exec the entrypoint so PUID/PGID are applied"


def test_dockerfile_does_not_pin_a_static_user():
    """USER is build-time only; it would win over the entrypoint's drop."""
    assert not re.search(r"^USER\s+\S+", _dockerfile(), re.M), \
        "a static USER cannot be overridden at runtime — drop privileges in the entrypoint"


# --- compose files ---------------------------------------------------------


def test_compose_files_expose_puid_pgid():
    for path in COMPOSE_FILES:
        text = path.read_text(encoding="utf-8")

        assert "PUID" in text, f"{path.name} should let operators set PUID"
        assert "PGID" in text, f"{path.name} should let operators set PGID"


def test_compose_files_default_puid_pgid():
    """Unset variables must fall back to the image defaults, not to empty."""
    for path in COMPOSE_FILES:
        text = path.read_text(encoding="utf-8")

        for name in ("PUID", "PGID"):
            # List syntax (`- PUID=x`) and mapping syntax (`PUID: x`) both occur
            # in these files, so only the substitution itself is asserted.
            pattern = rf"{name}\s*[:=]\s*\$\{{{name}:-{_env_default(name)}}}"
            assert re.search(pattern, text), \
                f"{path.name} needs a {name} default of {_env_default(name)}"


def test_compose_container_port_matches_dockerfile_port():
    """docker-compose.yml still published 8088:80 after O4 moved the app to 8080."""
    container_port = _env_default("PORT")

    for path in COMPOSE_FILES:
        for mapping in _compose_ports(path):
            published = mapping.split(":")[-1]

            assert published == container_port, \
                f"{path.name} maps to :{published}, but the container listens on :{container_port}"


# --- README ----------------------------------------------------------------


def test_readme_documents_puid_pgid():
    readme = README.read_text(encoding="utf-8")

    assert "PUID" in readme and "PGID" in readme
    for name in ("PUID", "PGID"):
        assert _env_default(name) in readme, f"README should state the default {name}"


def test_readme_explains_why_the_ids_matter():
    """The mount is owned by the host; the ids have to line up with it."""
    readme = README.read_text(encoding="utf-8")

    assert "/data" in readme
    assert "chown" in readme.lower()
