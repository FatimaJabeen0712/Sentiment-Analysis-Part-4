"""Encryption for stored tokens and signing for the OAuth ``state`` value.

The key comes from ``STUDIO_SECRET_KEY`` (a Fernet key) or, if absent, a key file created next to
the database with owner-only permissions. Losing the key means users must reconnect YouTube; it is
never logged or exported.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from config import STUDIO_DIR, get_secret

STATE_MAX_AGE = 15 * 60


def _key_bytes(key_dir: Path | None = None) -> bytes:
    env = get_secret("STUDIO_SECRET_KEY")
    if env:
        Fernet(env.encode())  # raises ValueError if malformed
        return env.encode()
    d = Path(key_dir or STUDIO_DIR)
    d.mkdir(parents=True, exist_ok=True)
    f = d / ".secret_key"
    if not f.exists():
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(Fernet.generate_key())
    return f.read_bytes().strip()


class Vault:
    def __init__(self, key_dir: Path | None = None):
        self._key = _key_bytes(key_dir)
        self._fernet = Fernet(self._key)

    def encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("Stored token cannot be decrypted (the secret key changed). Reconnect YouTube.") from exc

    def _mac(self, payload: str) -> str:
        return hmac.new(hashlib.sha256(self._key).digest(), payload.encode(), hashlib.sha256).hexdigest()[:32]

    def sign_state(self, user_id: int, now: float | None = None) -> str:
        payload = f"{user_id}.{int(now if now is not None else time.time())}"
        return f"{payload}.{self._mac(payload)}"

    def verify_state(self, state: str, user_id: int, now: float | None = None) -> bool:
        try:
            uid, ts, mac = state.split(".")
            if int(uid) != user_id:
                return False
            age = (now if now is not None else time.time()) - int(ts)
            return 0 <= age <= STATE_MAX_AGE and hmac.compare_digest(mac, self._mac(f"{uid}.{ts}"))
        except (ValueError, AttributeError):
            return False
