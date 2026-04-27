import os
import pytest
from cryptography.fernet import Fernet

from medusa.vault import Vault, VaultError, generate_key


@pytest.fixture
def fernet_key():
    return Fernet.generate_key().decode()


def test_round_trip_token(tmp_path, fernet_key, monkeypatch):
    monkeypatch.setenv("MEDUSA_KEY", fernet_key)
    v = Vault(tmp_path / "creds.json")
    v.store({"access_token": "abc", "refresh_token": "xyz"})
    out = v.load()
    assert out == {"access_token": "abc", "refresh_token": "xyz"}


def test_load_missing_returns_none(tmp_path, fernet_key, monkeypatch):
    monkeypatch.setenv("MEDUSA_KEY", fernet_key)
    v = Vault(tmp_path / "creds.json")
    assert v.load() is None


def test_missing_key_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("MEDUSA_KEY", raising=False)
    v = Vault(tmp_path / "creds.json")
    with pytest.raises(VaultError, match="MEDUSA_KEY"):
        v.store({"x": 1})


def test_ciphertext_does_not_contain_plaintext(tmp_path, fernet_key, monkeypatch):
    monkeypatch.setenv("MEDUSA_KEY", fernet_key)
    v = Vault(tmp_path / "creds.json")
    v.store({"access_token": "SUPER_SECRET_TOKEN_VALUE"})
    raw = (tmp_path / "creds.json").read_bytes()
    assert b"SUPER_SECRET_TOKEN_VALUE" not in raw


def test_keygen_returns_valid_fernet():
    key = generate_key()
    Fernet(key.encode())  # constructs without raising
