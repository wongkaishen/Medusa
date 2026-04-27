"""Fernet-encrypted credential vault for OAuth tokens."""
from __future__ import annotations

import json
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class VaultError(Exception):
    """Raised on vault errors (missing key, decryption failure)."""


def generate_key() -> str:
    """Generate a fresh Fernet key (str, base64-urlsafe)."""
    return Fernet.generate_key().decode()


class Vault:
    """Encrypts a single JSON-serialisable blob to disk."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _fernet(self) -> Fernet:
        key = os.environ.get("MEDUSA_KEY")
        if not key:
            raise VaultError("MEDUSA_KEY env var is not set")
        return Fernet(key.encode())

    def store(self, payload: dict) -> None:
        """Encrypt and write payload."""
        f = self._fernet()
        ciphertext = f.encrypt(json.dumps(payload).encode())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(ciphertext)
        os.chmod(self.path, 0o600)

    def load(self) -> dict | None:
        """Decrypt and return payload, or None if file does not exist."""
        if not self.path.exists():
            return None
        f = self._fernet()
        try:
            plaintext = f.decrypt(self.path.read_bytes())
        except InvalidToken as e:
            raise VaultError(
                "Vault decryption failed -- wrong MEDUSA_KEY or corrupted file"
            ) from e
        return json.loads(plaintext.decode())
