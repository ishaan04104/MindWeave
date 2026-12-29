from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from mindweave.backend.auth.tokens import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    hash_refresh_token,
)
from mindweave.backend.config import Settings

TEST_SECRET = "unit-test-secret-that-is-long-enough-0123456789"


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "environment": "test",
        "jwt_secret": TEST_SECRET,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_access_token_roundtrip() -> None:
    settings = make_settings()
    user_id = uuid.uuid4()
    session_id = uuid.uuid4()
    issued = create_access_token(user_id=user_id, session_id=session_id, settings=settings)
    assert issued.expires_in == settings.access_token_ttl_minutes * 60

    claims = decode_access_token(issued.token, settings=settings)
    assert claims.user_id == user_id
    assert claims.session_id == session_id
    assert claims.expires_at > datetime.now(UTC)


def test_expired_access_token_is_rejected() -> None:
    settings = make_settings()
    issued = create_access_token(
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        settings=settings,
        now=datetime.now(UTC) - timedelta(hours=2),
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(issued.token, settings=settings)


def test_token_signed_with_other_secret_is_rejected() -> None:
    issued = create_access_token(
        user_id=uuid.uuid4(), session_id=uuid.uuid4(), settings=make_settings()
    )
    other = make_settings(jwt_secret="a-completely-different-secret-value-0123456789")
    with pytest.raises(InvalidTokenError):
        decode_access_token(issued.token, settings=other)


def test_tampered_token_is_rejected() -> None:
    issued = create_access_token(
        user_id=uuid.uuid4(), session_id=uuid.uuid4(), settings=make_settings()
    )
    header, payload, signature = issued.token.split(".")
    tampered = f"{header}.{payload}.{'A' * len(signature)}"
    with pytest.raises(InvalidTokenError):
        decode_access_token(tampered, settings=make_settings())


def test_non_access_token_type_is_rejected() -> None:
    settings = make_settings()
    now = int(datetime.now(UTC).timestamp())
    token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "sid": str(uuid.uuid4()),
            "type": "refresh",
            "iss": settings.jwt_issuer,
            "iat": now,
            "exp": now + 600,
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(token, settings=settings)


def test_garbage_token_is_rejected() -> None:
    with pytest.raises(InvalidTokenError):
        decode_access_token("not-a-jwt", settings=make_settings())


def test_refresh_tokens_are_opaque_and_hashed() -> None:
    first = generate_refresh_token()
    second = generate_refresh_token()
    assert first != second
    assert len(first) >= 48

    digest = hash_refresh_token(first)
    assert len(digest) == 64
    assert digest == hash_refresh_token(first)
    assert digest != hash_refresh_token(second)
    assert first not in digest
