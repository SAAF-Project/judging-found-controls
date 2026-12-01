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

import anthropic
import httpx
import httpx2
import openai

SUPPORTED_PROVIDERS = ("anthropic", "openai", "ollama")

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-6"
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
SDK_OPTIONS = {"max_retries": 0, "timeout": 60.0}
PROVIDER_ERRORS = (anthropic.AnthropicError, openai.OpenAIError)
CLIENT_CONFIG_ERRORS = (ValueError, httpx.InvalidURL, httpx2.InvalidURL, *PROVIDER_ERRORS)


class ProviderConfigError(ValueError):
    """Raised when a provider cannot be configured from CLI args/env vars."""


def _checked_text(text: str, max_text_bytes: int | None) -> str:
    if max_text_bytes is not None and len(text.encode('utf-8')) > max_text_bytes:
        raise ValueError('Decoded verdict exceeds the byte limit')
    return text.strip()


class LLMClient:
    """Uniform interface over a chat-completion-style LLM backend."""

    def __init__(self, model: str) -> None:
        self.model = model

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int,
                 *, max_text_bytes: int | None = None) -> str:
        raise NotImplementedError


class AnthropicClient(LLMClient):
    def __init__(self, client, model: str) -> None:
        super().__init__(model)
        self._client = client

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int,
                 *, max_text_bytes: int | None = None) -> str:
        message = self._client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        if getattr(message, 'stop_reason', None) != 'end_turn':
            raise ValueError('Model response incomplete or completion unknown')
        content = getattr(message, 'content', None)
        if not isinstance(content, list) or not content:
            raise ValueError('Model returned no text verdict')
        if any(getattr(block, 'type', None) != 'text' or
               not isinstance(getattr(block, 'text', None), str) for block in content):
            raise ValueError('Model verdict must contain only text blocks')
        # Every returned block must contribute to a single verdict.
        return _checked_text("\n".join(block.text for block in content), max_text_bytes)


class OpenAICompatibleClient(LLMClient):
    """Used for the "openai" provider and for Ollama's OpenAI-compatible endpoint."""

    def __init__(self, client, model: str) -> None:
        super().__init__(model)
        self._client = client

    def complete(self, system_prompt: str, user_prompt: str, max_tokens: int,
                 *, max_text_bytes: int | None = None) -> str:
        response = self._client.chat.completions.create(
            model=self.model,
            max_tokens=max_tokens,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        choices = getattr(response, 'choices', None)
        if not isinstance(choices, list) or len(choices) != 1:
            raise ValueError('Model must return exactly one verdict choice')
        choice = choices[0]
        if getattr(choice, 'index', None) != 0 or getattr(choice, 'finish_reason', None) != 'stop':
            raise ValueError('Model response incomplete or completion unknown')
        message = getattr(choice, 'message', None)
        if getattr(message, 'role', None) != 'assistant':
            raise ValueError('Model must return an assistant message')
        if (getattr(message, 'refusal', None) or getattr(message, 'tool_calls', None)
                or getattr(message, 'function_call', None) or getattr(message, 'audio', None)):
            raise ValueError('Model verdict must contain text without refusals or other output')
        content = getattr(message, 'content', None)
        if not isinstance(content, str):
            raise ValueError('Model returned no text verdict')
        verdict = _checked_text(content, max_text_bytes)
        if not verdict:
            raise ValueError('Model returned no text verdict')
        return verdict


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

        kwargs = {
            "api_key": resolved_key,
            "http_client": anthropic.DefaultHttpxClient(follow_redirects=False),
            **SDK_OPTIONS,
        }
        if resolved_base_url:
            kwargs["base_url"] = resolved_base_url
        return AnthropicClient(anthropic.Anthropic(**kwargs), resolved_model)

    elif provider == "openai":
        resolved_model = resolved_model or DEFAULT_OPENAI_MODEL
        resolved_key = api_key or os.environ.get("OPENAI_API_KEY")
        if not resolved_key:
            raise ProviderConfigError("OPENAI_API_KEY is not set.")
        resolved_base_url = base_url or os.environ.get("OPENAI_BASE_URL")

        kwargs = {
            "api_key": resolved_key,
            "http_client": openai.DefaultHttpxClient(follow_redirects=False),
            **SDK_OPTIONS,
        }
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

        # The OpenAI SDK reads these headers even for non-OpenAI endpoints.
        if os.environ.get("OPENAI_CUSTOM_HEADERS"):
            raise ProviderConfigError("Unset OPENAI_CUSTOM_HEADERS before selecting Ollama.")
        client = openai.OpenAI(
            api_key=resolved_key, base_url=resolved_base_url, admin_api_key="",
            default_headers={"OpenAI-Organization": openai.omit, "OpenAI-Project": openai.omit},
            http_client=openai.DefaultHttpxClient(follow_redirects=False),
            **SDK_OPTIONS,
        )
        return OpenAICompatibleClient(client, resolved_model)

    else:
        raise ProviderConfigError(
            f"Unsupported provider. Choose one of: {', '.join(SUPPORTED_PROVIDERS)}"
        )
