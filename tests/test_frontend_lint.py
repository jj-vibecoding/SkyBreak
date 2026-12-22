"""Guard the frontend lint setup (fix-todo C1).

The review found `package.json` had only a `build` script — no `lint`, no
`start`, no `test`. `start` was added by the README fix; these tests cover the
lint half so it cannot disappear again.

Note: `react-scripts lint` does not exist (react-scripts rejects unknown
scripts), so the lint script invokes eslint directly with the
`eslint-config-react-app` preset that react-scripts already ships.
"""
import json
import pathlib

REPO = pathlib.Path(__file__).resolve().parent.parent
PKG = REPO / "frontend" / "package.json"
ESLINTRC = REPO / "frontend" / ".eslintrc.json"


def _pkg():
    return json.loads(PKG.read_text(encoding="utf-8"))


def test_package_json_has_lint_and_test_scripts():
    scripts = _pkg()["scripts"]

    assert "lint" in scripts, "package.json needs a lint script"
    assert "test" in scripts, "package.json needs a test script"
    assert "start" in scripts, "package.json needs a start script (README depends on it)"


def test_lint_script_does_not_use_react_scripts_lint():
    """`react-scripts lint` is not a real command — it fails with 'Unknown script'."""
    lint_cmd = _pkg()["scripts"]["lint"]

    assert "react-scripts lint" not in lint_cmd


def test_eslint_config_extends_react_app():
    """The preset must come from react-scripts, not a newly added dependency.

    Adding an eslint config package would force a package-lock regeneration,
    which broke `npm ci` in the Docker build (see fix-todo notes on O2).
    """
    assert ESLINTRC.exists(), "frontend/.eslintrc.json is required for `npm run lint`"
    cfg = json.loads(ESLINTRC.read_text(encoding="utf-8"))

    assert cfg.get("extends") == "react-app"


def test_eslint_preset_is_already_a_react_scripts_dependency():
    """No new dependency may be introduced for linting."""
    deps = _pkg().get("dependencies", {})
    dev_deps = _pkg().get("devDependencies", {})

    assert "eslint" not in deps and "eslint" not in dev_deps, (
        "eslint must stay a transitive react-scripts dependency"
    )
