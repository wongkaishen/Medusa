"""Pydantic-backed configuration loader for medusa.toml + env."""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

import tomlkit
from pydantic import BaseModel, Field


class ScanConfig(BaseModel):
    window: str = "30d"
    max_messages: int = 2000
    classify_batch_size: int = 25


class CapsConfig(BaseModel):
    max_writes_per_run: int = 50
    validator_batch_max: int = 200


class SlmConfig(BaseModel):
    provider: Literal["ollama"] = "ollama"
    model: str = "gemma3:4b"
    base_url: str = "http://localhost:11434"
    confidence_floor: float = Field(0.70, ge=0.0, le=1.0)


class BigLlmConfig(BaseModel):
    provider: Literal["anthropic", "openai", "google"] = "google"
    model: str = "gemini-2.5-flash"


class HeuristicsConfig(BaseModel):
    bulk_sender_domains: list[str] = Field(
        default_factory=lambda: [
            "mailchimp.com", "sendgrid.net", "mailgun.org",
            "amazonses.com", "salesforce.com", "constantcontact.com",
        ]
    )


class PathsConfig(BaseModel):
    state_dir: Path = Field(default_factory=lambda: Path("~/.medusa").expanduser())


class OptionsConfig(BaseModel):
    rfc8058_unsubscribe: bool = False


class MedusaConfig(BaseModel):
    scan: ScanConfig = Field(default_factory=ScanConfig)
    caps: CapsConfig = Field(default_factory=CapsConfig)
    slm: SlmConfig = Field(default_factory=SlmConfig)
    big_llm: BigLlmConfig = Field(default_factory=BigLlmConfig)
    heuristics: HeuristicsConfig = Field(default_factory=HeuristicsConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    options: OptionsConfig = Field(default_factory=OptionsConfig)


def load_config(toml_path: Path | None = None) -> MedusaConfig:
    """Load medusa.toml from CWD (or given path); fall back to defaults."""
    path = toml_path or (Path.cwd() / "medusa.toml")
    if not path.exists():
        return MedusaConfig()
    with path.open("rb") as f:
        data = tomllib.load(f)
    if "paths" in data and "state_dir" in data["paths"]:
        data["paths"]["state_dir"] = Path(data["paths"]["state_dir"]).expanduser()
    return MedusaConfig.model_validate(data)


# Fields the TUI is allowed to write back to medusa.toml. Lists and paths are
# omitted on purpose -- they need richer UI / are dangerous to mass-edit.
EDITABLE_FIELDS: dict[str, list[str]] = {
    "scan":    ["window", "max_messages", "classify_batch_size"],
    "caps":    ["max_writes_per_run", "validator_batch_max"],
    "slm":     ["provider", "model", "base_url", "confidence_floor"],
    "big_llm": ["provider", "model"],
    "options": ["rfc8058_unsubscribe"],
}


def save_config(
    cfg: MedusaConfig, toml_path: Path | None = None
) -> None:
    """Persist `cfg`'s editable fields back to `medusa.toml` atomically.

    Round-trips via tomlkit so user comments and key order survive. Only the
    fields listed in EDITABLE_FIELDS are written; anything else in the file
    (e.g. heuristics.bulk_sender_domains, paths.state_dir) is left untouched.

    Atomicity: writes to <path>.tmp then os.replace. A crash mid-write leaves
    the original file intact.
    """
    path = toml_path or (Path.cwd() / "medusa.toml")
    if path.exists():
        doc = tomlkit.parse(path.read_text())
    else:
        doc = tomlkit.document()

    cfg_dict = cfg.model_dump(mode="json")
    for section, keys in EDITABLE_FIELDS.items():
        section_data = cfg_dict.get(section, {})
        if section not in doc:
            doc[section] = tomlkit.table()
        table = doc[section]
        for key in keys:
            if key in section_data:
                table[key] = _to_toml_value(section_data[key])

    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(tomlkit.dumps(doc))
    os.replace(tmp, path)


def _to_toml_value(value: Any) -> Any:
    """Coerce a Python value into a tomlkit-friendly scalar."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, str)):
        return value
    return str(value)
