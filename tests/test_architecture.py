"""Architecture dependency gate (docs/ARCHITECTURE.md, section "Слои и правила зависимостей").

The layer rules are enforced here instead of being described in prose only: a change that adds a
forbidden import fails CI. Imports inside functions count too, a lazy import is still a dependency.

Known violations that already exist are listed in KNOWN_VIOLATIONS. The list may only shrink:
  * a new forbidden import fails `test_no_new_layer_violations`;
  * a baseline entry that no longer exists fails `test_baseline_is_not_stale`, so whoever removed
    the dependency also deletes the line and the ratchet tightens.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Top-level internal units. `run` is the composition root and may import anything.
UNITS = {"config", "database", "services", "features", "bot", "webapp", "run"}

# unit -> internal units it may depend on (itself is always allowed).
ALLOWED: dict[str, set[str]] = {
    "config": set(),
    "database": {"config"},
    # Execution engine and exchange access: must not know about UI or add-ons.
    # Add-ons plug in through hooks (pre_order_hooks, trade_closed_listeners, on_alert).
    "services": {"config", "database"},
    # Feature domain packages are pure: stdlib + other feature packages only.
    # The single adapter features/integration.py is checked as its own unit below.
    "features": set(),
    "features.integration": {"config", "database", "services"},
    # Presentation layers. They talk to each other only through services/hooks, never directly.
    "bot": {"config", "database", "services", "features"},
    "webapp": {"config", "database", "services", "features"},
    "run": UNITS - {"run"},
}

# (importing file, imported unit) pairs that predate this gate. Remove a line when you fix it.
KNOWN_VIOLATIONS: set[tuple[str, str]] = {
    # Mini App calls bot.handlers for autotrade launch, pin refresh, bot username and support
    # notifications: business logic lives in the bot layer. Target: move launch_autotrade and
    # notification sending into services/, give webapp a notifier hook. BACKLOG ARCH-3.
    ("webapp/api.py", "bot"),
    # Adapter reaches into bot.handlers to register signal_card_extras. Target: run.py registers
    # the bot-side extra itself, integration only exposes the function. BACKLOG ARCH-3.
    ("features/integration.py", "bot"),
}


def _unit_of(rel: Path) -> str | None:
    parts = rel.parts
    if parts[0] in {"tests", "scripts"} or "tests" in parts:
        return None  # tests may import anything
    if rel.as_posix() == "features/integration.py":
        return "features.integration"
    top = parts[0] if len(parts) > 1 else rel.stem
    return top if top in UNITS else None


def _imported_units(tree: ast.AST, rel: Path) -> set[str]:
    found: set[str] = set()
    pkg = rel.parent.parts
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import: resolve against the file's package
                base = pkg[: len(pkg) - (node.level - 1)] if node.level > 1 else pkg
                names = [".".join([*base, node.module] if node.module else base)]
            elif node.module:
                names = [node.module]
        for name in names:
            top = name.split(".")[0]
            if top in UNITS:
                found.add(top)
    return found


def _violations() -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if rel.parts[0].startswith(".") or "venv" in rel.parts[0]:
            continue
        unit = _unit_of(rel)
        if unit is None:
            continue
        own = unit.split(".")[0]
        allowed = ALLOWED[unit] | {own}
        for dep in _imported_units(ast.parse(path.read_text(encoding="utf-8")), rel):
            if dep not in allowed:
                out.add((rel.as_posix(), dep))
    return out


def test_no_new_layer_violations():
    new = _violations() - KNOWN_VIOLATIONS
    assert not new, (
        "Forbidden cross-layer imports (see docs/ARCHITECTURE.md, layer rules):\n"
        + "\n".join(f"  {f} -> {d}" for f, d in sorted(new))
        + "\nUse a hook in services/ or move the code to the right layer instead of importing upward."
    )


def test_baseline_is_not_stale():
    gone = KNOWN_VIOLATIONS - _violations()
    assert not gone, (
        "These known violations are fixed, delete them from KNOWN_VIOLATIONS:\n"
        + "\n".join(f"  {f} -> {d}" for f, d in sorted(gone))
    )


def test_gate_detects_violations():
    """The scanner itself works: an upward import from services/ is reported."""
    tree = ast.parse("def f():\n    from bot.handlers import x\n")
    assert _imported_units(tree, Path("services/autotrader.py")) == {"bot"}
    tree = ast.parse("from . import ledger\nfrom ..risk_of_ruin import evaluate\n")
    assert _imported_units(tree, Path("features/track_record/service.py")) == {"features"}
