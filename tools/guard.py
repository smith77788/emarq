"""Executable engineering rules: secrets, dangerous patterns, layer dependencies, money-float ratchet.

Usage:
    python tools/guard.py                    # all checks, whole repo
    python tools/guard.py --files a.py b.py  # all checks, only these files (Claude Code / pre-commit hooks)
    python tools/guard.py --staged           # only files staged in git
    python tools/guard.py --update-baseline  # lower the money-float baseline after removing floats

Exit code 1 = at least one violation. Stdlib only, so it runs before `pip install`.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tools" / "money_float_baseline.json"

SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", "vendor", "data"}
TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".md", ".json", ".toml", ".ini", ".yml", ".yaml", ".txt", ".sh", ""}

# ------------------------------------------------------------------ 1. secrets
SECRET_PATTERNS = [
    ("Telegram bot token", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}")),
    ("Fernet key", re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}=(?![A-Za-z0-9])")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("assigned secret", re.compile(
        r"(?i)\b(api_secret|secret_key|bybit_secret|encryption_key|bot_token|private_key)\s*[=:]\s*['\"][^'\"\s]{16,}['\"]")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI API key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("BIP-39 mnemonic", re.compile(r"(?i)\b(mnemonic|seed[_ ]?phrase)\s*[=:]\s*['\"](?:[a-z]+\s+){11,23}[a-z]+['\"]")),
]
FORBIDDEN_FILES = [re.compile(p) for p in (r"(^|/)\.env$", r"\.db(-\w+)?$", r"(^|/)data/", r"\.pem$", r"\.key$")]

# ------------------------------------------------------- 2. dangerous patterns
# (pattern, message, path regex where it is allowed)
DANGER_PATTERNS = [
    (re.compile(r"\.withdraw\s*\("), "exchange withdrawal call: real-funds operation, needs owner authorization", None),
    (re.compile(r"shell\s*=\s*True"), "subprocess with shell=True", r"^tools/"),
    (re.compile(r"verify\s*=\s*False"), "TLS verification disabled", None),
    (re.compile(r"(?<![\w.])eval\s*\("), "eval()", None),
    (re.compile(r"(?<![\w.])exec\s*\("), "exec()", None),
    (re.compile(r"pickle\.loads?\s*\("), "pickle deserialization", None),
    (re.compile(r"execute\(\s*f[\"']"), "f-string SQL (use parameters)", None),
    (re.compile(r"\byaml\.load\s*\((?![^)]*SafeLoader)"), "unsafe yaml.load", None),
]

# ------------------------------------------------------- 3. layer dependencies
LAYERS = {"config", "database", "services", "bot", "webapp", "features", "run"}
ALLOWED_DEPS = {
    "config": set(),
    "database": {"config"},
    "services": {"config", "database"},
    "bot": {"config", "database", "services", "features"},
    "webapp": {"config", "database", "services", "features"},
    "features": set(),            # pure domain: stdlib + features only (see features/README.md)
    "run": LAYERS - {"run"},      # composition root
}
# Adapter files: their own allowed set instead of their layer's (still no reverse import into webapp).
FILE_DEPS = {
    "features/integration.py": {"config", "database", "services", "features"},
}
# Known, reviewed exceptions. Shrink this list; never grow it without an ADR in docs/ARCHITECTURE.md.
DEP_EXCEPTIONS = {
    ("features/integration.py", "bot"),   # adapter: notifier/signal-card hooks live in bot.handlers
    ("webapp/api.py", "bot"),             # lazy imports of bot.handlers helpers (ADR-002)
}

# ---------------------------------------------------------- 4. money floats
# Financial modules: every float() / REAL here is debt toward Decimal / integer minor units.
MONEY_PATHS = [
    "services/autotrader.py", "services/market_data.py", "services/backtest.py", "database/db.py",
    "webapp/api.py", "features/risk_of_ruin", "features/track_record", "features/trust_wallet",
    "features/support_pool", "features/demo_shadow", "features/battle_leagues",
]


def rel(p: Path) -> str:
    return p.resolve().relative_to(ROOT).as_posix()


def is_test(path: str) -> bool:
    return "/tests/" in f"/{path}" or Path(path).name.startswith("test_")


def all_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if out.returncode == 0 and out.stdout.strip():
        return [f for f in out.stdout.splitlines() if (ROOT / f).is_file()]
    return [rel(p) for p in ROOT.rglob("*") if p.is_file() and not SKIP_DIRS & set(p.parts)]


def staged_files() -> list[str]:
    out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
                         cwd=ROOT, capture_output=True, text=True)
    return [f for f in out.stdout.splitlines() if f]


def read(path: str) -> str | None:
    p = ROOT / path
    if p.suffix not in TEXT_SUFFIXES or not p.is_file() or p.stat().st_size > 1_000_000:
        return None
    try:
        return p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def check_secrets(files: list[str]) -> list[str]:
    errors = []
    for f in files:
        if f == ".env.example":
            continue
        if any(rx.search(f) for rx in FORBIDDEN_FILES):
            errors.append(f"{f}: file must never be committed (secrets/data)")
            continue
        text = read(f)
        if text is None or f.startswith("tools/guard.py"):
            continue
        for name, rx in SECRET_PATTERNS:
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                if "guard: allow-secret" in text.splitlines()[line - 1]:
                    continue
                errors.append(f"{f}:{line}: possible {name}")
    return errors


def check_danger(files: list[str]) -> list[str]:
    errors = []
    for f in files:
        if not f.endswith(".py") or is_test(f) or f == "tools/guard.py":
            continue
        text = read(f) or ""
        for i, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#") or "guard: allow" in line:
                continue
            for rx, msg, allowed in DANGER_PATTERNS:
                if rx.search(line) and not (allowed and re.search(allowed, f)):
                    errors.append(f"{f}:{i}: {msg}")
    return errors


def layer_of(path: str) -> str | None:
    top = path.split("/")[0]
    if top.endswith(".py"):
        top = top[:-3]
    return top if top in LAYERS else None


def imports_of(tree: ast.AST) -> list[tuple[int, str]]:
    found = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            found += [(n.lineno, a.name.split(".")[0]) for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            found.append((n.lineno, n.module.split(".")[0]))
    return found


def check_layers(files: list[str], full_scan: bool = False) -> list[str]:
    errors = []
    used: set[tuple[str, str]] = set()
    for f in files:
        layer = layer_of(f)
        if not f.endswith(".py") or layer is None or is_test(f):
            continue
        try:
            tree = ast.parse(read(f) or "", filename=f)
        except SyntaxError as e:
            errors.append(f"{f}:{e.lineno}: syntax error: {e.msg}")
            continue
        for lineno, mod in imports_of(tree):
            allowed = FILE_DEPS.get(f, ALLOWED_DEPS[layer])
            if mod not in LAYERS or mod == layer or mod in allowed:
                continue
            if (f, mod) in DEP_EXCEPTIONS:
                used.add((f, mod))
                continue
            errors.append(f"{f}:{lineno}: layer '{layer}' must not import '{mod}' (docs/ARCHITECTURE.md)")
    if full_scan:  # ratchet: an exception that is no longer needed must be removed from DEP_EXCEPTIONS
        for f, mod in sorted(DEP_EXCEPTIONS - used):
            errors.append(f"tools/guard.py: stale DEP_EXCEPTIONS entry ({f!r}, {mod!r}); delete it")
    return errors


def money_files() -> list[str]:
    out = []
    for p in MONEY_PATHS:
        target = ROOT / p
        if target.is_file():
            out.append(p)
        elif target.is_dir():
            out += sorted(rel(x) for x in target.rglob("*.py") if not is_test(rel(x)))
    return out


def float_count(path: str) -> int:
    text = read(path) or ""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return 0
    calls = sum(1 for n in ast.walk(tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "float")
    annotations = len(re.findall(r":\s*float\b|->\s*float\b", text))
    sql_real = len(re.findall(r"\bREAL\b", text))
    return calls + annotations + sql_real


def check_money_floats(files: list[str] | None) -> tuple[list[str], list[str]]:
    baseline = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    targets = money_files() if files is None else [f for f in files if f in set(money_files())]
    errors, notes = [], []
    for f in targets:
        now, allowed = float_count(f), baseline.get(f, 0)
        if now > allowed:
            errors.append(f"{f}: float money usages grew {allowed} -> {now}. Use Decimal or integer minor units "
                          f"(docs/ARCHITECTURE.md#money). Never raise the baseline to pass.")
        elif now < allowed:
            notes.append(f"{f}: float usages dropped {allowed} -> {now}; run `python tools/guard.py --update-baseline`")
    return errors, notes


def update_baseline() -> None:
    old = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    new = {f: float_count(f) for f in money_files()}
    grown = [f for f in new if f in old and new[f] > old[f]]
    if grown:
        sys.exit("refusing to raise the baseline (ratchet only goes down): " + ", ".join(grown))
    BASELINE.write_text(json.dumps(new, indent=2, sort_keys=True) + "\n")
    print(f"baseline written: {sum(new.values())} float usages in {len(new)} files")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="*")
    ap.add_argument("--staged", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    args = ap.parse_args()
    if args.update_baseline:
        update_baseline()
        return 0

    scope: list[str] | None
    if args.staged:
        scope = staged_files()
    elif args.files is not None:
        scope = []
        for f in args.files:
            p = Path(f)
            p = p if p.is_absolute() else Path.cwd() / p
            try:
                scope.append(rel(p))
            except ValueError:
                continue  # outside the repo
    else:
        scope = None
    files = all_files() if scope is None else [f for f in scope if (ROOT / f).is_file()]

    errors = check_secrets(files) + check_danger(files) + check_layers(files, full_scan=scope is None)
    money_errors, notes = check_money_floats(scope)
    errors += money_errors
    for n in notes:
        print(f"note: {n}")
    if errors:
        print("GUARD FAILED:", *errors, sep="\n  ", file=sys.stderr)
        return 1
    print(f"guard: OK ({len(files)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
