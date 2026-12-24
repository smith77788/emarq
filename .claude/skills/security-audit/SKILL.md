---
name: security-audit
description: Security review of BinoDex App code or a diff - Telegram initData auth, API key storage and permissions, secrets, IDOR, rate limits, XSS/CSP, dependency risk. Use before merging auth/keys/money endpoints or on request.
---
# Security audit

## 1. Automated
```bash
python tools/guard.py                                  # secrets, eval/exec/pickle, shell=True, verify=False, f-string SQL, .withdraw(
python -m pytest -q tests/test_api_security.py tests/test_safety.py tests/test_data_integrity.py
git diff origin/railway...HEAD --stat                  # scope of the review
```
Optional if network allows: `pip install pip-audit && pip-audit -r requirements.txt` (report; do not auto-upgrade).

## 2. Manual checklist (only for touched areas)
- Auth: every route depends on `current_user`; sensitive actions on fresh `initData`; `DEV_MODE` impossible on Railway.
- Ownership: each trade/session/key id is filtered by `user_id` (IDOR).
- Keys: Fernet-encrypted, masked in responses and logs, Withdraw refused (fail closed), one Bybit UID per account.
- Secrets: nothing from `.env`/`config` in responses, logs, exceptions, or the frontend bundle.
- Input: amounts/pairs/sides validated server-side; SQL parameterized; identifiers whitelisted.
- Abuse: rate limits on exchange-reaching and heavy endpoints; Orbis/referral farming paths.
- Frontend: output escaped, no unescaped `innerHTML`, CSP headers intact.
- Real funds: no new transfer/withdraw path without owner authorization.

## 3. Output
Findings only with a concrete path: `P0|P1|P2 · file:line · scenario · fix · test`. Then "checked, nothing found" list.
