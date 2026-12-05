"""
Shared LLM Configuration for all use cases.

Provides model presets and helper functions to get LLM configurations.
"""

import os
from typing import Optional

# Model presets - add new models here
MODEL_PRESETS = {
    # OpenAI models
    "gpt-4o": {
        "model": "gpt-4o",
        "api_key_env": "OPENAI_API_KEY",
        "temperature": 0.0,
    },
    "gpt-4o-mini": {
        "model": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
        "temperature": 0.0,
    },
    "gpt-4-turbo": {
        "model": "gpt-4-turbo",
        "api_key_env": "OPENAI_API_KEY",
        "temperature": 0.0,
    },
    # Local/custom models
    "gpt-oss-120b": {
        "model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        # Self-hosted endpoint; override via LLM_BASE_URL for your own server.
                "api_key": os.environ.get("OPENAI_API_KEY", ""),
        "temperature": 0.0,
    },
    # Claude models (via LiteLLM or compatible endpoint)
    "claude-3-5-sonnet": {
        "model": "claude-3-5-sonnet-20241022",
        "api_key_env": "ANTHROPIC_API_KEY",
        "temperature": 0.0,
    },
}

# Default model
DEFAULT_MODEL = "gpt-4o-mini"  # the model reported in the paper


def get_llm_config(model: Optional[str] = None) -> dict:
    """
    Get LLM configuration for a given model name.

    Args:
        model: Model name (e.g., "gpt-4o-mini", "gpt-oss-120b").
               If None, uses DEFAULT_MODEL.

    Returns:
        LLM configuration dict ready for use with AG2/autogen.

    Raises:
        ValueError: If model is not found in presets.
    """
    import os

    if model is None:
        model = DEFAULT_MODEL

    if model not in MODEL_PRESETS:
        available = ", ".join(sorted(MODEL_PRESETS.keys()))
        raise ValueError(f"Unknown model: {model}. Available: {available}")

    preset = MODEL_PRESETS[model].copy()

    # Resolve API key from environment if specified
    if "api_key_env" in preset:
        env_var = preset.pop("api_key_env")
        api_key = os.environ.get(env_var)
        if not api_key:
            raise ValueError(f"Environment variable {env_var} not set for model {model}")
        preset["api_key"] = api_key

    return preset


def list_models() -> list[str]:
    """Return list of available model names."""
    return sorted(MODEL_PRESETS.keys())


def add_model_argument(parser, default: str = None):
    """
    Add --model argument to an argparse parser.

    Args:
        parser: argparse.ArgumentParser instance
        default: Default model name (uses DEFAULT_MODEL if None)
    """
    if default is None:
        default = DEFAULT_MODEL

    parser.add_argument(
        "--model",
        type=str,
        default=default,
        choices=list_models(),
        help=f"LLM model to use (default: {default})"
    )
