from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModelProfile:
    name: str
    provider: str
    provider_model_id: str
    context_window: int | None = None
    default_max_output_tokens: int | None = None
    supports_tools: bool = True
    supports_streaming: bool = True
    token_count_strategy: str = "provider_usage"
