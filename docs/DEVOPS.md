# DevOps: CI, release gate, deploy

## Release gate (one command, everywhere)
`python tools/release_gate.py` (full) / `--fast`. The same gate runs in:
- git `pre-push` hook (`.githooks/`, enabled by `git config core.hooksPath .githooks`; Claude sessions do it automatically);
- GitHub Actions `.github/workflows/tests.yml` on every PR and push to `railway`;
- before any agent reports "ready" (`.claude/skills/release-gate`).

| Gate | Tool | Fast | Catches |
|---|---|---|---|
| guard | `tools/guard.py` | yes | secrets, dangerous calls, layer violations, money-float ratchet |
| deploy config | `tools/check_config.py` | yes | env var read in code but missing from `.env.example`; `railway.json` start file / healthcheck route missing; `.python-version` vs CI mismatch |
| lint | `ruff check .` (`ruff.toml`) | yes | syntax errors, undefined names, redefinitions, mutable defaults, bare `except`, `eval`/`shell=True` |
| financial invariants | `tests/test_financial_invariants.py` | yes | money/ledger invariants |
| security | `bandit -lll -iii` | no | high-severity + high-confidence findings only |
| tests | `pytest` | no | full suite |
| dependency audit | `pip-audit` (CI job, weekly too) | no | known CVEs in pinned deps |

Missing tool: locally a loud `SKIP ... UNVERIFIED`; with `CI=1` it is a **failure**. Install tools: `pip install -r requirements-ci.txt`.

## GitHub Actions is red: not the code
Every run since #1 (85+ runs) ends in ~3 s with no runner, no steps and no logs (log download returns 404).
That pattern means GitHub refuses to start the job at the account level, before any code runs.
The repo is **private**, so Actions uses the account's paid/free minutes. The gate passes locally (see PR).

Owner fix (King, ~2 min):
1. Open any run, e.g. https://github.com/smith77788/emarq/actions — the red job shows an annotation with the exact reason
   (typically "account is locked due to a billing issue" or "spending limit needs to be increased").
2. https://github.com/settings/billing — fix the payment method / unlock the account, and under
   *Budgets and alerts* allow Actions spending (or check that free minutes are not used up).
3. Re-run the latest run on `railway` (Actions → run → *Re-run all jobs*).

Alternatives if billing is not an option: make the repo public (Actions free; exposes the code, not recommended),
or a self-hosted runner. Until CI runs, the pre-push hook is the only enforced barrier.

## Railway
- Builder Nixpacks, `python run.py`, healthcheck `/api/health`, 1 replica, volume `/data` (`railway.json`).
- Python version comes from `.python-version`; CI uses the same file. Every requirement is an exact pin and
  must be installable on that version (CI installs exactly like the Railway build).
- After CI is green once: Railway service → Settings → enable **Wait for CI** so a push to `railway` deploys only
  after GitHub checks pass. Do not enable it while Actions is broken: every deploy would hang.
- Real secrets live only in Railway variables. Names and meaning are in `.env.example` (enforced by the gate).
- Deploys, variable or volume changes are made by the owner only (blocked for agents in `.claude/hooks/pre_bash.py`).

## Agent guardrails and branch protection
- `scripts/check.sh`: every fast check (< 2 min) plus the tests for what the branch changed. The Stop hook
  (`.claude/hooks/on-stop.sh`, cloud sessions only, three tries) and the `check` CI job run the same script.
- `.claude/settings.json` deny rules block `.env` reads, commands that discard work, pushes to `railway`,
  `gh pr merge` and edits to the guardrails. Claude Code Projects threads don't load repo settings or hooks,
  so CI and branch protection are what actually hold there.
- Owner action, GitHub → Settings → Branches → `railway`: require a pull request, require the status checks
  `check (scripts/check.sh)` and `release gate (invariants, security, full tests)` (source: GitHub Actions),
  require conversations resolved and the branch up to date, apply to admins. The release gate must be green on
  `railway` first, or every PR is blocked. Skip "require code-owner review" while one person authors and
  approves (GitHub doesn't let you approve your own PR).
