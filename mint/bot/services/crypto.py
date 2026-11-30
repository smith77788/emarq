"""Symmetric encryption for OAuth tokens at rest (Fernet)."""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from bot.config import settings


class TokenCrypto:
    def __init__(self, key: str) -> None:
        if not key:
            raise RuntimeError("TOKEN_ENCRYPTION_SECRET is not set")
        self._f = Fernet(key.encode())

    def encrypt(self, plaintext: str) -> str:
        return self._f.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._f.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise RuntimeError("cannot decrypt stored token (key changed?)") from exc


crypto = TokenCrypto(settings.token_encryption_secret)
