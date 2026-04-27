from datetime import timedelta
import pytest
from freezegun import freeze_time

from medusa.idempotency import IdempotencyCache


def test_put_then_get(tmp_path):
    c = IdempotencyCache(tmp_path / "idem.db")
    c.put("key1", {"result": "ok"}, ttl_seconds=60)
    assert c.get("key1") == {"result": "ok"}


def test_get_missing_returns_none(tmp_path):
    c = IdempotencyCache(tmp_path / "idem.db")
    assert c.get("nope") is None


def test_ttl_expiry(tmp_path):
    with freeze_time("2026-04-26 12:00:00") as frozen:
        c = IdempotencyCache(tmp_path / "idem.db")
        c.put("k", {"v": 1}, ttl_seconds=60)
        assert c.get("k") == {"v": 1}
        frozen.tick(delta=timedelta(seconds=61))
        assert c.get("k") is None


def test_overwrite(tmp_path):
    c = IdempotencyCache(tmp_path / "idem.db")
    c.put("k", {"v": 1}, ttl_seconds=60)
    c.put("k", {"v": 2}, ttl_seconds=60)
    assert c.get("k") == {"v": 2}
