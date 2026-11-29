"""Repository secret scan: fails CI if a credential is committed (security gate).

Runs over every tracked text file. Patterns cover what this project handles: the Telegram bot
token, the Fernet ENCRYPTION_KEY, Bybit API key/secret pairs, LLM provider keys and private keys.
A real hit means: rotate the credential first (it is already in git history), then remove it.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_SUFFIXES = {".otf", ".ttf", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".pdf"}
SKIP_PARTS = {"vendor"}  # minified third-party bundles

PATTERNS = {
    "telegram bot token": re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b"),
    "fernet key": re.compile(r"ENCRYPTION_KEY\s*[=:]\s*[\"']?[A-Za-z0-9_-]{43}="),
    "api key/secret literal": re.compile(
        r"(?i)\b(api[_-]?secret|api[_-]?key|secret[_-]?key|bot[_-]?token)\b\s*[=:]\s*[\"'][A-Za-z0-9]{16,}[\"']"),
    "anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "openai key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}"),
    "aws access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
}
FORBIDDEN_FILES = re.compile(r"(^|/)(\.env|\.fernet\.key|.*\.pem|.*\.db)$")


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return [f for f in out.splitlines() if f]
    except (OSError, subprocess.CalledProcessError):
        return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


def scan_text(text: str) -> list[str]:
    return [name for name, rx in PATTERNS.items() if rx.search(text)]


def test_patterns_catch_known_shapes():
    # assembled at runtime so this file itself never matches the scan
    tg = "12345678" + "9:AA" + "B" * 33
    fernet = "ENCRYPTION_KEY=" + "A" * 43 + "="
    bybit = 'api_secret = "' + "x1" * 18 + '"'
    for sample in (tg, fernet, bybit):
        assert scan_text(sample), sample
    assert not scan_text('BOT_TOKEN = _env("BOT_TOKEN")')
    assert not scan_text("ENCRYPTION_KEY=")


def test_no_secret_files_tracked():
    bad = [f for f in tracked_files() if FORBIDDEN_FILES.search(f)]
    assert not bad, f"secret-bearing files are tracked by git: {bad}"


def test_no_secrets_in_tracked_files():
    hits = []
    for rel in tracked_files():
        path = ROOT / rel
        if path.suffix.lower() in SKIP_SUFFIXES or SKIP_PARTS & set(path.parts) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for name in scan_text(text):
            hits.append(f"{rel}: {name}")
    assert not hits, "possible secrets committed (rotate them, then remove):\n" + "\n".join(hits)
