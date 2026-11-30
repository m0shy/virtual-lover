"""Policy for browser-managed and startup-approved AstrBot models."""
from __future__ import annotations

from urllib.parse import urlsplit

MODEL_BASES = frozenset({"https://api.deepseek.com/v1", "https://api.openai.com/v1", "https://ark.cn-beijing.volces.com/api/v3"})
MODEL_HOSTS = frozenset(urlsplit(base).hostname for base in MODEL_BASES)
MODEL_TYPES = frozenset({"openai_chat_completion", "openai_embedding"})
UNREVIEWED_MODEL_OPTIONS = ("proxy", "transport", "header", "verify_ssl", "extra_client", "trust_env", "base_url", "webhook")


def model_base(value) -> str | None:
    if isinstance(value, str) and value.removesuffix("/") in MODEL_BASES:
        return value.removesuffix("/")
    return None


def model_options_allowed(cfg: dict, required_type: str | None = None) -> bool:
    kind = cfg.get("type")
    return (isinstance(kind, str) and kind in MODEL_TYPES and (required_type is None or kind == required_type)
            and model_base(cfg.get("api_base")) is not None
            and not any(value not in (None, "", [], {}) for key, value in cfg.items()
                        if any(term in key.lower() for term in UNREVIEWED_MODEL_OPTIONS)))
