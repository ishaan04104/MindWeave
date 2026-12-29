"""Provider credentials, live catalogs, and persistent chat regression tests."""

import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.backend.models import ProviderCredential
from mindweave.backend.providers import router, service
from mindweave.gateway.models import ProviderKind
from tests.helpers import API, bearer
from tests.integration.test_relationships import register_owner


def test_chat_history_contains_each_turn_once(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens, _, workspace = register_owner(client)
    root = f"{API}/workspaces/{workspace}"
    calls: list[list[dict[str, str]]] = []

    def complete(*args: Any, **kwargs: Any) -> str:
        calls.append(kwargs["messages"])
        return "Remembered."

    monkeypatch.setattr(router, "complete", complete)
    first = client.post(
        f"{root}/chat", headers=bearer(tokens),
        json={"message": "My project is Cedar.", "include_context": False},
    )
    assert first.status_code == 200, first.text
    thread = first.json()["thread_id"]
    second = client.post(
        f"{root}/chat", headers=bearer(tokens),
        json={"message": "What is my project?", "thread_id": thread, "include_context": False},
    )
    assert second.status_code == 200, second.text
    assert [m["content"] for m in calls[0][1:]] == ["My project is Cedar."]
    assert [m["content"] for m in calls[1][1:]] == [
        "My project is Cedar.", "Remembered.", "What is my project?",
    ]
    history = client.get(f"{root}/threads/{thread}", headers=bearer(tokens))
    assert len(history.json()["messages"]) == 4
    assert len(history.json()["results"]) == 2
    assert history.json()["results"][0]["payload"]["provider"] == "ollama"
    blocked = client.post(
        f"{root}/chat", headers=bearer(tokens),
        json={"message": "Hello", "provider": "groq", "local_only": True},
    )
    assert blocked.status_code == 422


def test_credentials_are_encrypted_and_not_returned(
    client: TestClient, db_session: Session,
) -> None:
    tokens, _, workspace = register_owner(client)
    root = f"{API}/workspaces/{workspace}/providers"
    response = client.put(
        f"{root}/groq", headers=bearer(tokens),
        json={"api_key": "private-test-key", "model": "example"},
    )
    assert response.status_code == 200
    assert "private-test-key" not in response.text
    credential = db_session.scalar(select(ProviderCredential))
    assert credential is not None
    assert credential.encrypted_api_key
    assert "private-test-key" not in credential.encrypted_api_key
    assert "private-test-key" not in client.get(root, headers=bearer(tokens)).text


def test_google_discovery_paginates_and_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["x-goog-api-key"] == "secret"
        assert "secret" not in str(request.url)
        if "pageToken" not in request.url.params:
            return httpx.Response(200, json={
                "models": [
                    {"name": "models/gemini-test",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/embed", "supportedGenerationMethods": ["embedContent"]},
                ],
                "nextPageToken": "page2",
            })
        return httpx.Response(200, json={"models": [
            {"name": "models/gemma-test", "supportedGenerationMethods": ["generateContent"]},
        ]})

    real_client = httpx.Client
    monkeypatch.setattr(service.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
    assert service.discover_models(
        ProviderKind.GOOGLE, base_url="https://example.test", api_key="secret"
    ) == ["gemini-test", "gemma-test"]
    assert len(requests) == 2


def test_ollama_connection_error_is_actionable(monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    real_client = httpx.Client
    monkeypatch.setattr(service.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
    with pytest.raises(service.ProviderError, match="ollama serve"):
        service.discover_models(
            ProviderKind.OLLAMA, base_url="http://localhost:11434", api_key=None
        )


def test_google_preserves_conversation_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "secret"
        turns = json.loads(request.content)["contents"]
        assert [turn["role"] for turn in turns] == ["user", "model", "user"]
        assert turns[0]["parts"][0]["text"] == "Instructions\n\nHello"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "First part"}, {"text": "Second part"},
        ]}}]})

    real_client = httpx.Client
    monkeypatch.setattr(service.httpx, "Client",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
    answer = service.complete(
        ProviderKind.GOOGLE, base_url="https://example.test", api_key="secret", model="gemma",
        messages=[
            {"role": "system", "content": "Instructions"},
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
            {"role": "user", "content": "Continue"},
        ],
    )
    assert answer == "First part\nSecond part"
