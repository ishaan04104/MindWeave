"""Access tokens (short-lived JWT) and refresh tokens (opaque, stored hashed).

An access token is bound to a server-side ``AuthSession`` through its ``sid``
claim. Every authenticated request re-checks that session, so logging out or
revoking a session invalidates outstanding access tokens immediately.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from mindweave.backend.config import Settings

ACCESS_TOKEN_TYPE = "access"


class InvalidTokenError(Exception):
    """Raised when an access token is missing, malformed, expired or forged."""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class IssuedAccessToken:
    token: str
    expires_in: int  # seconds


def create_access_token(
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    settings: Settings,
    now: datetime | None = None,
) -> IssuedAccessToken:
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=settings.access_token_ttl_minutes)
    payload = {
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": str(uuid.uuid4()),  # unique token id: same-second tokens never collide
        "type": ACCESS_TOKEN_TYPE,
        "iss": settings.jwt_issuer,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return IssuedAccessToken(token=token, expires_in=int((expires_at - issued_at).total_seconds()))


def decode_access_token(token: str, *, settings: Settings) -> AccessTokenClaims:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "sid", "type", "iss", "iat", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("Invalid or expired access token") from exc
    if payload.get("type") != ACCESS_TOKEN_TYPE:
        raise InvalidTokenError("Invalid or expired access token")
    try:
        user_id = uuid.UUID(str(payload["sub"]))
        session_id = uuid.UUID(str(payload["sid"]))
        expires_at = datetime.fromtimestamp(int(payload["exp"]), tz=UTC)
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidTokenError("Invalid or expired access token") from exc
    return AccessTokenClaims(user_id=user_id, session_id=session_id, expires_at=expires_at)


def generate_refresh_token() -> str:
    """Return a new high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    """SHA-256 hex digest; only the digest is persisted."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
