"""Provider selection for OpenAI-compatible chat completions."""

from .openai import DEFAULT_ENDPOINTS, OpenAIProvider
from .chatgpt_plan import ChatGPTPlanProvider


def get_provider(model_spec, custom_endpoint=""):
    spec = model_spec if isinstance(model_spec, dict) else {}
    provider = str(spec.get("provider") or "").strip().lower()
    if provider == "chatgpt_plan":
        return ChatGPTPlanProvider()
    endpoint = spec.get("endpoint") or (custom_endpoint if provider == "custom" else "")
    if not provider or provider in {"anthropic", "gemini", "ollama", "jev", "typesafe"}:
        raise ValueError("Selected provider is unavailable. Choose a chat model in Settings.")
    if not DEFAULT_ENDPOINTS.get(provider) and not endpoint:
        raise ValueError("Configure an OpenAI-compatible endpoint for the selected provider.")
    return OpenAIProvider()
