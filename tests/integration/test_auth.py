from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from mindweave.backend.auth.tokens import create_access_token
from mindweave.backend.config import get_settings
from mindweave.backend.models import AuthSession, User
from tests.helpers import (
    API,
    DEFAULT_PASSWORD,
    bearer,
    login,
    personal_workspace,
    register,
)


def test_register_returns_tokens_and_personal_workspace(client: TestClient) -> None:
    tokens = register(client, "Alice@Example.com", full_name="Alice Example")
    assert set(tokens) >= {"access_token", "refresh_token", "token_type", "expires_in"}
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] == get_settings().access_token_ttl_minutes * 60

    me = client.get(f"{API}/auth/me", headers=bearer(tokens))
    assert me.status_code == 200
    body = me.json()
    assert body["email"] == "alice@example.com"  # normalised
    assert body["full_name"] == "Alice Example"
    assert body["is_active"] is True
    assert "password_hash" not in body

    workspace = personal_workspace(client, tokens)
    assert workspace["name"] == "Alice Example's workspace"
    assert workspace["role"] == "owner"


def test_register_rejects_duplicate_email_case_insensitively(client: TestClient) -> None:
    register(client, "dup@example.com")
    again = client.post(
        f"{API}/auth/register",
        json={
            "email": "DUP@Example.com",
            "password": DEFAULT_PASSWORD,
            "full_name": "Someone Else",
        },
    )
    assert again.status_code == 409
    assert "already exists" in again.json()["detail"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"password": "short1"},  # too short
        {"password": "alllettersonly"},  # no digit
        {"password": "1234567890123"},  # no letter
        {"email": "not-an-email"},
        {"full_name": "   "},
        {"is_admin": True},  # unknown field
    ],
)
def test_register_validates_input(client: TestClient, overrides: dict[str, Any]) -> None:
    payload: dict[str, Any] = {
        "email": "new@example.com",
        "password": DEFAULT_PASSWORD,
        "full_name": "New User",
    }
    payload.update(overrides)
    response = client.post(f"{API}/auth/register", json=payload)
    assert response.status_code == 422, response.text


def test_password_is_stored_as_argon2_hash(client: TestClient, db_session: Session) -> None:
    register(client, "hash@example.com", password=DEFAULT_PASSWORD)
    user = db_session.scalar(select(User).where(User.email == "hash@example.com"))
    assert user is not None
    assert user.password_hash != DEFAULT_PASSWORD
    assert user.password_hash.startswith("$argon2id$")
    assert DEFAULT_PASSWORD not in user.password_hash


def test_login_success_and_failures(client: TestClient) -> None:
    register(client, "login@example.com", full_name="Login User")

    tokens = login(client, "LOGIN@Example.com")  # email matching is case-insensitive
    assert client.get(f"{API}/auth/me", headers=bearer(tokens)).status_code == 200

    wrong = client.post(
        f"{API}/auth/login",
        json={"email": "login@example.com", "password": "WrongPassword9"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "Incorrect email or password"

    unknown = client.post(
        f"{API}/auth/login",
        json={"email": "nobody@example.com", "password": DEFAULT_PASSWORD},
    )
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == "Incorrect email or password"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-a-token"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer "},
    ],
)
def test_protected_endpoint_requires_valid_bearer_token(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.get(f"{API}/auth/me", headers=headers)
    assert response.status_code == 401
    assert response.headers.get("www-authenticate") == "Bearer"


def test_refresh_rotates_token_and_rejects_reuse(client: TestClient) -> None:
    tokens = register(client, "refresh@example.com")

    first = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert first.status_code == 200
    rotated = first.json()
    assert rotated["refresh_token"] != tokens["refresh_token"]
    assert rotated["access_token"] != tokens["access_token"]
    assert rotated["token_type"] == "bearer"

    # The old refresh token is single-use.
    reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert reuse.status_code == 401

    # The rotated pair works, and can be rotated again.
    assert client.get(f"{API}/auth/me", headers=bearer(rotated)).status_code == 200
    second = client.post(f"{API}/auth/refresh", json={"refresh_token": rotated["refresh_token"]})
    assert second.status_code == 200
    assert second.json()["refresh_token"] != rotated["refresh_token"]


def test_refresh_rejects_unknown_token(client: TestClient) -> None:
    response = client.post(f"{API}/auth/refresh", json={"refresh_token": "x" * 64})
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid or expired refresh token"


def test_logout_revokes_access_and_refresh_tokens(client: TestClient) -> None:
    tokens = register(client, "logout@example.com")

    logout = client.post(f"{API}/auth/logout", headers=bearer(tokens))
    assert logout.status_code == 204

    # The access token bound to the revoked session stops working immediately.
    after = client.get(f"{API}/auth/me", headers=bearer(tokens))
    assert after.status_code == 401

    # The refresh token cannot revive the session either.
    refresh = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 401

    # Logout itself requires authentication.
    assert client.post(f"{API}/auth/logout").status_code == 401


def test_sessions_are_independent(client: TestClient) -> None:
    first = register(client, "multi@example.com")
    second = login(client, "multi@example.com")
    assert first["access_token"] != second["access_token"]
    assert first["refresh_token"] != second["refresh_token"]

    assert client.post(f"{API}/auth/logout", headers=bearer(first)).status_code == 204
    assert client.get(f"{API}/auth/me", headers=bearer(first)).status_code == 401
    assert client.get(f"{API}/auth/me", headers=bearer(second)).status_code == 200
    still_valid = client.post(
        f"{API}/auth/refresh", json={"refresh_token": second["refresh_token"]}
    )
    assert still_valid.status_code == 200


def test_expired_access_token_is_rejected(client: TestClient, db_session: Session) -> None:
    register(client, "expired@example.com")
    user = db_session.scalar(select(User).where(User.email == "expired@example.com"))
    assert user is not None
    session_row = db_session.scalar(select(AuthSession).where(AuthSession.user_id == user.id))
    assert session_row is not None

    expired = create_access_token(
        user_id=user.id,
        session_id=session_row.id,
        settings=get_settings(),
        now=datetime.now(UTC) - timedelta(hours=2),
    )
    response = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired.token}"})
    assert response.status_code == 401


def test_inactive_user_cannot_authenticate(client: TestClient, db_session: Session) -> None:
    tokens = register(client, "disabled@example.com")
    user = db_session.scalar(select(User).where(User.email == "disabled@example.com"))
    assert user is not None
    user.is_active = False
    db_session.commit()

    assert client.get(f"{API}/auth/me", headers=bearer(tokens)).status_code == 401

    login_response = client.post(
        f"{API}/auth/login",
        json={"email": "disabled@example.com", "password": DEFAULT_PASSWORD},
    )
    assert login_response.status_code == 403

    refresh = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refresh.status_code == 401


def test_refresh_token_is_not_stored_in_plaintext(client: TestClient, db_session: Session) -> None:
    tokens = register(client, "stored@example.com")
    sessions = db_session.scalars(select(AuthSession)).all()
    assert len(sessions) == 1
    stored = sessions[0].refresh_token_hash
    assert len(stored) == 64
    assert tokens["refresh_token"] not in stored
