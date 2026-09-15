"""
LLM provider abstraction for the judging-found-controls agent.

Supports Anthropic, OpenAI (or any OpenAI-compatible endpoint), and Ollama
(via its built-in OpenAI-compatible endpoint) behind one uniform interface.

Environment variables:
    AGENT_PROVIDER      Provider to use: "anthropic" (default), "openai", or "ollama".
    AGENT_MODEL         Model name/ID. Falls back to a provider-specific default,
                         except for "ollama" which has none and must be set explicitly.

    ANTHROPIC_API_KEY   Required when provider is "anthropic".
    ANTHROPIC_BASE_URL  Optional override, e.g. for a self-hosted Anthropic-compatible proxy.

    OPENAI_API_KEY      Required when provider is "openai".
    OPENAI_BASE_URL     Optional override, e.g. for a self-hosted OpenAI-compatible endpoint.

    OLLAMA_BASE_URL     Optional override (default: http://localhost:11434/v1).
    OLLAMA_API_KEY      Optional — Ollama does not validate it (default: "ollama").
"""

import os
from typing import Optional

SUPPORTED_PROVIDERS = ("anthropic", "openai", "ollama")

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


class ProviderConfigError(ValueError):
    """Raised when a provider cannot be configured from CLI args/env vars."""


class LLMClient:
    """Uniform interface over a chat-completion-style LLM backend."""

    def __init__(self, model: str) -> None:
        self.model = model

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
        raise NotImplementedError


class AnthropicClient(LLMClient):
    def __init__(self, client, model: str) -> None:
        super().__init__(model)
        self._client = client

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
        message = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return message.content[0].text.strip()


class OpenAICompatibleClient(LLMClient):
    """Used for the "openai" provider and for Ollama's OpenAI-compatible endpoint."""

    def __init__(self, client, model: str) -> None:
        super().__init__(model)
        self._client = client

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
        response = self._client.chat.completions.create(
            model=self.model,
            max_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        return response.choices[0].message.content.strip()


def build_client(
    provider: str,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> LLMClient:
    """Construct an LLMClient for the given provider.

    Any argument left as None falls back to the corresponding environment
    variable, then to a provider-specific default where one exists.
    """
    provider = provider.lower()
    resolved_model = model or os.environ.get("AGENT_MODEL")

    if provider == "anthropic":
        resolved_model = resolved_model or DEFAULT_ANTHROPIC_MODEL
        resolved_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not resolved_key:
            raise ProviderConfigError("ANTHROPIC_API_KEY is not set.")
        resolved_base_url = base_url or os.environ.get("ANTHROPIC_BASE_URL")

        import anthropic

        kwargs = {"api_key": resolved_key}
        if resolved_base_url:
            kwargs["base_url"] = resolved_base_url
        return AnthropicClient(anthropic.Anthropic(**kwargs), resolved_model)

    elif provider == "openai":
        resolved_model = resolved_model or DEFAULT_OPENAI_MODEL
        resolved_key = api_key or os.environ.get("OPENAI_API_KEY")
        if not resolved_key:
            raise ProviderConfigError("OPENAI_API_KEY is not set.")
        resolved_base_url = base_url or os.environ.get("OPENAI_BASE_URL")

        import openai

        kwargs = {"api_key": resolved_key}
        if resolved_base_url:
            kwargs["base_url"] = resolved_base_url
        return OpenAICompatibleClient(openai.OpenAI(**kwargs), resolved_model)

    elif provider == "ollama":
        if not resolved_model:
            raise ProviderConfigError(
                "A model is required for the ollama provider — pass --model or set "
                "AGENT_MODEL to the name of a model you have pulled (e.g. 'llama3.1')."
            )
        resolved_base_url = base_url or os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1"
        resolved_key = api_key or os.environ.get("OLLAMA_API_KEY") or "ollama"

        import openai

        client = openai.OpenAI(api_key=resolved_key, base_url=resolved_base_url)
        return OpenAICompatibleClient(client, resolved_model)

    else:
        raise ProviderConfigError(
            f"Unsupported provider {provider!r}. Supported providers: {', '.join(SUPPORTED_PROVIDERS)}"
        )
