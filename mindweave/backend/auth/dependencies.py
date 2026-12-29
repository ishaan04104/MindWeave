"""FastAPI dependencies for authentication."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from mindweave.backend.auth.tokens import InvalidTokenError, decode_access_token
from mindweave.backend.config import Settings, get_settings
from mindweave.backend.database import get_db
from mindweave.backend.models import AuthSession, User

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT access token issued by /api/v1/auth/login or /api/v1/auth/register",
)


@dataclass(frozen=True, slots=True)
class AuthContext:
    user: User
    session: AuthSession


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthContext:
    """Validate the bearer token and its server-side session; return user + session."""
    if credentials is None or not credentials.credentials:
        raise _unauthorized("Not authenticated")
    try:
        claims = decode_access_token(credentials.credentials, settings=settings)
    except InvalidTokenError as exc:
        raise _unauthorized(str(exc)) from exc

    session = db.get(AuthSession, claims.session_id)
    now = datetime.now(UTC)
    if (
        session is None
        or session.user_id != claims.user_id
        or session.revoked_at is not None
        or session.expires_at <= now
    ):
        raise _unauthorized("Session is no longer valid")

    user = db.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise _unauthorized("Account is not active")

    return AuthContext(user=user, session=session)


CurrentAuth = Annotated[AuthContext, Depends(get_current_auth)]


def get_current_user(auth: CurrentAuth) -> User:
    return auth.user


CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
