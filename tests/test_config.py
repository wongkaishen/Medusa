import os
from pathlib import Path

import pytest

from medusa.config import MedusaConfig, load_config


def test_load_config_uses_defaults_when_toml_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = load_config()
    assert cfg.scan.window == "30d"
    assert cfg.caps.max_writes_per_run == 50
    assert cfg.slm.confidence_floor == 0.70


def test_load_config_reads_toml(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "medusa.toml").write_text(
        '[scan]\nwindow = "7d"\nmax_messages = 500\n'
    )
    cfg = load_config()
    assert cfg.scan.window == "7d"
    assert cfg.scan.max_messages == 500


def test_state_dir_expands_user(tmp_path, monkeypatch):
    # expanduser() uses HOME on POSIX, USERPROFILE on Windows — set both.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    cfg = load_config()
    assert str(cfg.paths.state_dir).startswith(str(tmp_path))
