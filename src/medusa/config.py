"""Pydantic-backed configuration loader for medusa.toml + env."""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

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
