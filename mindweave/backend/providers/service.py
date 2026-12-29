"""Small provider adapters used by the chat endpoint."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from mindweave.backend.config import Settings
from mindweave.backend.models import ProviderCredential
from mindweave.gateway.models import ProviderKind
from mindweave.security.credentials import decrypt_secret


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    kind: ProviderKind
    default_model: str
    default_url: str
    requires_api_key: bool
    models: tuple[str, ...]


PROVIDER_SPECS: dict[ProviderKind, ProviderSpec] = {
    ProviderKind.OLLAMA: ProviderSpec(
        ProviderKind.OLLAMA,
        "qwen2.5:1.5b",
        "http://127.0.0.1:11434",
        False,
        ("qwen2.5:1.5b", "llama3.2:1b", "gemma3:1b"),
    ),
    ProviderKind.GROQ: ProviderSpec(
        ProviderKind.GROQ,
        "llama-3.1-8b-instant",
        "https://api.groq.com/openai/v1",
        True,
        ("llama-3.1-8b-instant", "llama-3.3-70b-versatile"),
    ),
    ProviderKind.GOOGLE: ProviderSpec(
        ProviderKind.GOOGLE,
        "gemini-2.0-flash",
        "https://generativelanguage.googleapis.com/v1beta",
        True,
        ("gemini-2.0-flash", "gemini-2.5-flash"),
    ),
    ProviderKind.HUGGINGFACE: ProviderSpec(
        ProviderKind.HUGGINGFACE,
        "HuggingFaceH4/zephyr-7b-beta",
        "https://router.huggingface.co/v1",
        True,
        ("HuggingFaceH4/zephyr-7b-beta", "meta-llama/Llama-3.2-3B-Instruct"),
    ),
}


class ProviderError(RuntimeError):
    """A provider could not complete a request."""


def spec_for(provider: ProviderKind) -> ProviderSpec:
    return PROVIDER_SPECS[provider]


def resolve_config(
    provider: ProviderKind,
    credential: ProviderCredential | None,
    settings: Settings,
    requested_model: str | None = None,
) -> tuple[ProviderSpec, str, str, str | None]:
    spec = spec_for(provider)
    base_url = (
        credential.base_url if credential and credential.base_url else spec.default_url
    ).rstrip("/")
    model = requested_model or (credential.model if credential else spec.default_model)
    api_key = (
        decrypt_secret(credential.encrypted_api_key, settings)
        if credential and credential.encrypted_api_key
        else None
    )
    if spec.requires_api_key and not api_key:
        raise ProviderError(f"{provider.value} requires an API key in Models & APIs")
    if credential and not credential.enabled:
        raise ProviderError(f"{provider.value} is disabled in Models & APIs")
    return spec, base_url, model, api_key


def complete(
    provider: ProviderKind,
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    messages: list[dict[str, str]],
) -> str:
    timeout = httpx.Timeout(90.0, connect=8.0)
    with httpx.Client(timeout=timeout) as client:
        try:
            if provider is ProviderKind.OLLAMA:
                response = client.post(
                    f"{base_url}/api/chat",
                    json={"model": model, "messages": messages, "stream": False},
                )
                payload = response.json()
                response.raise_for_status()
                content = payload.get("message", {}).get("content")
            elif provider in {ProviderKind.GROQ, ProviderKind.HUGGINGFACE}:
                response = client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model, "messages": messages, "temperature": 0.2},
                )
                payload = response.json()
                response.raise_for_status()
                content = payload.get("choices", [{}])[0].get("message", {}).get("content")
            else:
                response = client.post(
                    f"{base_url}/models/{model}:generateContent?key={api_key}",
                    json={
                        "contents": [
                            {
                                "role": "user" if item["role"] == "user" else "model",
                                "parts": [{"text": item["content"]}],
                            }
                            for item in messages
                        ]
                    },
                )
                payload = response.json()
                response.raise_for_status()
                content = (
                    payload.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text")
                )
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            detail = response.text[:300] if "response" in locals() else str(exc)
            raise ProviderError(f"{provider.value} request failed: {detail}") from exc
    if not isinstance(content, str) or not content.strip():
        raise ProviderError(f"{provider.value} returned no text")
    return content.strip()
