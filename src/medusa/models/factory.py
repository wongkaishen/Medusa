"""Provider factory keyed by config."""
from __future__ import annotations

from medusa.config import MedusaConfig
from medusa.models.anthropic_llm import AnthropicLlm
from medusa.models.base import BigLlmProvider, SlmProvider
from medusa.models.google_llm import GoogleLlm
from medusa.models.ollama_slm import OllamaSlm


def get_slm(cfg: MedusaConfig) -> SlmProvider:
    if cfg.slm.provider == "ollama":
        return OllamaSlm(model=cfg.slm.model, base_url=cfg.slm.base_url)
    raise NotImplementedError(f"SLM provider '{cfg.slm.provider}' not supported")


def get_big_llm(cfg: MedusaConfig) -> BigLlmProvider:
    if cfg.big_llm.provider == "anthropic":
        return AnthropicLlm(model=cfg.big_llm.model)
    if cfg.big_llm.provider == "google":
        return GoogleLlm(model=cfg.big_llm.model)
    raise NotImplementedError(
        f"big-LLM provider '{cfg.big_llm.provider}' not implemented in v0.1"
    )
