"""Guard against the dead frontend components coming back (C4).

`Layout.jsx` and `AirportsTab.js` had zero importers: AirportsTab was merged
into FlightsTab in f9cafea but the file stayed, and Layout was never wired up.
Both were still counted by any future grep/lint pass, so deleting them is only
useful if something stops them reappearing.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parent.parent
SRC = REPO / "frontend" / "src"

# Components that must not exist any more.
DEAD = ["Layout.jsx", "AirportsTab.js"]


def _source_files():
    return sorted(
        p for p in SRC.rglob("*")
        if p.suffix in (".js", ".jsx") and p.is_file()
    )


def test_dead_components_are_gone():
    for name in DEAD:
        assert not (SRC / "components" / name).exists(), (
            f"{name} has no importers and must stay deleted"
        )


def test_no_source_file_imports_a_dead_component():
    pattern = re.compile(r"import\s+\w+\s+from\s+['\"][^'\"]*(Layout|AirportsTab)['\"]")

    offenders = [
        str(p.relative_to(REPO))
        for p in _source_files()
        if pattern.search(p.read_text(encoding="utf-8"))
    ]

    assert offenders == [], f"dead component still imported by: {offenders}"


def test_every_component_is_imported_somewhere():
    """No component file may be orphaned.

    App.js is the entry point and is imported by index.js, so it is exempt.
    """
    files = _source_files()
    entry = {"App.js", "index.js"}

    orphans = []
    for path in files:
        if path.name in entry:
            continue
        stem = path.stem
        referenced = any(
            re.search(rf"from\s+['\"][^'\"]*{re.escape(stem)}['\"]", other.read_text(encoding="utf-8"))
            for other in files if other is not path
        )
        if not referenced:
            orphans.append(str(path.relative_to(REPO)))

    assert orphans == [], f"orphaned frontend components: {orphans}"
