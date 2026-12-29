"""Small provider adapters used by the chat endpoint."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass

import httpx

from mindweave.backend.config import Settings
from mindweave.backend.models import ProviderCredential
from mindweave.gateway.models import ProviderKind
from mindweave.security.credentials import decrypt_secret
from mindweave.security.guardrails import scan_text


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
        (
            "llama-3.1-8b-instant",
            "llama-3.3-70b-versatile",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3.8-27b",
        ),
    ),
    ProviderKind.GOOGLE: ProviderSpec(
        ProviderKind.GOOGLE,
        "gemini-2.5-flash",
        "https://generativelanguage.googleapis.com/v1beta",
        True,
        (
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini-2.5-flash-lite",
            "gemini-2.0-flash",
            "gemma-3-27b-it",
            "gemma-3-12b-it",
            "gemma-3-4b-it",
            "gemma-3-1b-it",
        ),
    ),
    ProviderKind.HUGGINGFACE: ProviderSpec(
        ProviderKind.HUGGINGFACE,
        "openai/gpt-oss-120b",
        "https://router.huggingface.co/v1",
        True,
        (
            "openai/gpt-oss-120b",
            "Qwen/Qwen3-8B",
            "meta-llama/Llama-3.3-70B-Instruct",
            "deepseek-ai/DeepSeek-R1",
            "deepseek-ai/DeepSeek-V4.1-Flash-1017",
        ),
    ),
}


class ProviderError(RuntimeError):
    """A provider could not complete a request."""


class GuardrailBlockedError(ProviderError):
    """An outbound model call was blocked by prompt-injection guardrails."""


def _apply_input_guardrails(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Redact secrets/PII on all messages and block high-severity user injections."""
    safe_messages: list[dict[str, str]] = []
    for msg in messages:
        report = scan_text(msg["content"])
        if msg["role"] != "system" and report.prompt_injection and report.severity == "high":
            raise GuardrailBlockedError(f"Blocked by guardrails: {', '.join(report.findings)}")
        safe_messages.append({"role": msg["role"], "content": report.sanitized_text})
    return safe_messages


def spec_for(provider: ProviderKind) -> ProviderSpec:
    return PROVIDER_SPECS[provider]


_GOOGLE_EXCLUDED_TOKENS = (
    "imagen",
    "veo",
    "tts",
    "audio",
    "whisper",
    "embed",
    "aqa",
    "bisheng",
    "robotics",
    "computer-use",
    "deep-research",
    "nano-banana",
    "flash-image",
    "live",
    "learnlm",
    "tuning",
    "gemini-1.0",
    "gemini-1.5",
    "-001",
    "-002",
    "exp-",
    "-exp",
)


def _is_relevant_google_model(model_id: str) -> bool:
    lowered = model_id.casefold()
    if not (lowered.startswith("gemini-") or lowered.startswith("gemma-")):
        return False
    return not any(token in lowered for token in _GOOGLE_EXCLUDED_TOKENS)


def discover_models(provider: ProviderKind, *, base_url: str, api_key: str | None) -> list[str]:
    """Discover the live catalog, filtered to relevant text-chat models."""
    headers = (
        {"x-goog-api-key": api_key or ""}
        if provider is ProviderKind.GOOGLE
        else {"Authorization": f"Bearer {api_key}"}
        if api_key
        else {}
    )
    models: set[str] = set()
    try:
        with httpx.Client(timeout=20) as client:
            page = ""
            while True:
                response = client.get(
                    f"{base_url}/{'api/tags' if provider is ProviderKind.OLLAMA else 'models'}",
                    headers=headers,
                    params={"pageToken": page} if page else {},
                )
                response.raise_for_status()
                data = response.json()
                if provider is ProviderKind.OLLAMA:
                    models.update(item["name"] for item in data.get("models", []))
                elif provider is ProviderKind.GOOGLE:
                    for item in data.get("models", []):
                        if "generateContent" not in item.get("supportedGenerationMethods", []):
                            continue
                        clean_id = item["name"].removeprefix("models/")
                        if _is_relevant_google_model(clean_id):
                            models.add(clean_id)
                else:
                    models.update(
                        item["id"]
                        for item in data.get("data", [])
                        if not any(
                            x in item["id"].lower()
                            for x in ("whisper", "orpheus", "guard", "embedding")
                        )
                    )
                page = data.get("nextPageToken", "") if provider is ProviderKind.GOOGLE else ""
                if not page:
                    break
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise ProviderError(_error_message(provider, exc)) from exc
    return sorted(models)


def _error_message(provider: ProviderKind, exc: Exception) -> str:
    if isinstance(exc, httpx.ConnectError):
        return (
            "Cannot reach Ollama. Start `ollama serve`, then refresh installed models. "
            "The base URL must be reachable from the backend (normally http://127.0.0.1:11434)."
            if provider is ProviderKind.OLLAMA
            else f"Cannot connect to {provider.value}."
        )
    if isinstance(exc, httpx.TimeoutException):
        return f"{provider.value} timed out; the model may still be loading. Try again."
    if isinstance(exc, httpx.HTTPStatusError):
        return (
            f"{provider.value} returned HTTP {exc.response.status_code}: {exc.response.text[:300]}"
        )
    return f"{provider.value} returned an invalid response."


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
    enforce_guardrails: bool = True,
) -> str:
    # Single centralized guardrail layer BEFORE every outbound model call.
    safe_messages = _apply_input_guardrails(messages) if enforce_guardrails else messages
    timeout = httpx.Timeout(90.0, connect=8.0)
    with httpx.Client(timeout=timeout) as client:
        try:
            if provider is ProviderKind.OLLAMA:
                response = client.post(
                    f"{base_url}/api/chat",
                    json={"model": model, "messages": safe_messages, "stream": False},
                )
                response.raise_for_status()
                payload = response.json()
                content = payload.get("message", {}).get("content")
            elif provider in {ProviderKind.GROQ, ProviderKind.HUGGINGFACE}:
                response = client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={"model": model, "messages": safe_messages, "temperature": 0.2},
                )
                response.raise_for_status()
                payload = response.json()
                content = payload.get("choices", [{}])[0].get("message", {}).get("content")
            else:
                # Gemma does not support systemInstruction. Prepend instructions to
                # the first user turn, preserving alternating conversation roles.
                instructions = "\n\n".join(
                    item["content"] for item in safe_messages if item["role"] == "system"
                )
                turns = [dict(item) for item in safe_messages if item["role"] != "system"]
                if instructions and turns:
                    turns[0]["content"] = instructions + "\n\n" + turns[0]["content"]
                response = client.post(
                    f"{base_url}/models/{model.removeprefix('models/')}:generateContent",
                    headers={"x-goog-api-key": api_key or ""},
                    json={
                        "contents": [
                            {
                                "role": "model" if item["role"] == "assistant" else "user",
                                "parts": [{"text": item["content"]}],
                            }
                            for item in turns
                        ]
                    },
                )
                response.raise_for_status()
                payload = response.json()
                parts = payload.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                content = "\n".join(
                    part["text"]
                    for part in parts
                    if isinstance(part.get("text"), str) and not part.get("thought")
                )
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            raise ProviderError(_error_message(provider, exc)) from exc
    if not isinstance(content, str) or not content.strip():
        raise ProviderError(f"{provider.value} returned no text")
    cleaned = content.strip()
    return scan_text(cleaned).sanitized_text if enforce_guardrails else cleaned


def stream_complete(
    provider: ProviderKind,
    *,
    base_url: str,
    model: str,
    api_key: str | None,
    messages: list[dict[str, str]],
    enforce_guardrails: bool = True,
) -> Iterator[str]:
    """Stream text deltas from Ollama, Groq, Hugging Face, or Google AI Studio."""
    safe_messages = _apply_input_guardrails(messages) if enforce_guardrails else messages
    timeout = httpx.Timeout(120.0, connect=8.0)
    with httpx.Client(timeout=timeout) as client:
        try:
            if provider is ProviderKind.OLLAMA:
                url = f"{base_url}/api/chat"
                headers: dict[str, str] = {}
                body: dict[str, object] = {
                    "model": model,
                    "messages": safe_messages,
                    "stream": True,
                }
            elif provider in {ProviderKind.GROQ, ProviderKind.HUGGINGFACE}:
                url = f"{base_url}/chat/completions"
                headers = {"Authorization": f"Bearer {api_key}"}
                body = {
                    "model": model,
                    "messages": safe_messages,
                    "temperature": 0.2,
                    "stream": True,
                }
            else:
                instructions = "\n\n".join(
                    item["content"] for item in safe_messages if item["role"] == "system"
                )
                turns = [dict(item) for item in safe_messages if item["role"] != "system"]
                if instructions and turns:
                    turns[0]["content"] = instructions + "\n\n" + turns[0]["content"]
                url = f"{base_url}/models/{model.removeprefix('models/')}:streamGenerateContent"
                headers = {"x-goog-api-key": api_key or ""}
                body = {
                    "contents": [
                        {
                            "role": "model" if item["role"] == "assistant" else "user",
                            "parts": [{"text": item["content"]}],
                        }
                        for item in turns
                    ]
                }
            pending = ""
            params = {"alt": "sse"} if provider is ProviderKind.GOOGLE else None
            with client.stream("POST", url, headers=headers, json=body, params=params) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line:
                        continue
                    raw = line.removeprefix("data:").strip()
                    if not raw or raw == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(raw)
                    except ValueError:
                        continue
                    delta = ""
                    if provider is ProviderKind.OLLAMA:
                        delta = str(chunk.get("message", {}).get("content") or "")
                    elif provider in {ProviderKind.GROQ, ProviderKind.HUGGINGFACE}:
                        choices = chunk.get("choices") or []
                        if choices:
                            delta = str(choices[0].get("delta", {}).get("content") or "")
                    else:
                        parts = (
                            (chunk.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                        )
                        delta = "".join(
                            p["text"]
                            for p in parts
                            if isinstance(p.get("text"), str) and not p.get("thought")
                        )
                    if not delta:
                        continue
                    if not enforce_guardrails:
                        yield delta
                        continue
                    pending += delta
                    # Keep a small trailing window so secrets/PII split across chunks
                    # (e.g. sk-..., Aadhaar) are still redacted before reaching the client.
                    if len(pending) >= 96:
                        split_at = pending.rfind(" ", 0, len(pending) - 40)
                        if split_at == -1:
                            split_at = len(pending) - 40
                        if split_at > 0:
                            yield scan_text(pending[:split_at]).sanitized_text
                            pending = pending[split_at:]
            if pending:
                yield scan_text(pending).sanitized_text if enforce_guardrails else pending
        except httpx.HTTPError as exc:
            raise ProviderError(_error_message(provider, exc)) from exc
