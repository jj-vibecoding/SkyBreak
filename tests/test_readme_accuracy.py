"""Regression tests for the documented development workflow.

The README used to claim the API runs on port 5000 and that the frontend is
started with ``npm start`` — but the app listens on port 80 and package.json
had no ``start`` script, so neither instruction worked.
"""
import json
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parent.parent
README = REPO / "README.md"
PACKAGE = REPO / "frontend" / "package.json"


def _readme():
    return README.read_text(encoding="utf-8")


def _app_port():
    """The port the backend binds to when PORT is unset.

    The container runs unprivileged and cannot bind 80, so the port is
    configurable; 80 stays the default for local development.
    """
    source = (REPO / "skybreak" / "app.py").read_text(encoding="utf-8")
    match = re.search(r'app\.run\([^)]*port=(?:int\([^)]*\)|\d+)', source)
    default = re.search(r'get\("PORT",\s*"(\d+)"\)', source)
    return int(default.group(1) if default else match.group(0).rsplit("=", 1)[1])


def test_readme_does_not_claim_port_5000():
    """The backend binds to 80, not 5000."""
    assert "port 5000" not in _readme().lower()


def test_readme_port_matches_app_run():
    """The documented port is the port the app actually uses."""
    documented = re.search(r"API on port (\d+)", _readme()).group(1)

    assert documented == str(_app_port())


def test_frontend_has_start_script():
    """The README tells users to run `npm start`, so it must exist."""
    scripts = json.loads(PACKAGE.read_text(encoding="utf-8"))["scripts"]

    assert "start" in scripts
    assert "build" in scripts


def test_dev_proxy_targets_backend_port():
    """`npm start` is only useful if /api requests reach the backend.

    CRA's `proxy` field is used rather than a setupProxy.js +
    http-proxy-middleware devDependency, so no lockfile change is needed.
    """
    scripts = json.loads(PACKAGE.read_text(encoding="utf-8"))
    target = scripts.get("proxy", "")

    assert target, "package.json needs a 'proxy' field for `npm start`"
    assert f"localhost:{_app_port()}" in target


def test_lockfile_untouched_by_dev_proxy():
    """The dev proxy must not require a lockfile change.

    An earlier attempt added http-proxy-middleware as a devDependency; that
    forced a lockfile regeneration which broke `npm ci` in CI.
    """
    pkg = json.loads(PACKAGE.read_text(encoding="utf-8"))

    assert "http-proxy-middleware" not in pkg.get("dependencies", {})
    assert "http-proxy-middleware" not in pkg.get("devDependencies", {})


def test_readme_mentions_production_build_layout():
    """Document how to serve the built frontend from Flask."""
    assert "FRONTEND_BUILD_DIR" in _readme()
