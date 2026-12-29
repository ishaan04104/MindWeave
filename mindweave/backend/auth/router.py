"""Authentication endpoints: register, login, refresh, logout, me."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mindweave.backend.auth.dependencies import AppSettings, CurrentAuth, DbSession
from mindweave.backend.auth.passwords import DUMMY_PASSWORD_HASH, hash_password, verify_password
from mindweave.backend.auth.tokens import (
    create_access_token,
    generate_refresh_token,
    hash_refresh_token,
)
from mindweave.backend.config import Settings
from mindweave.backend.models import (
    AuthSession,
    User,
    Workspace,
    WorkspaceMember,
    WorkspaceRole,
)
from mindweave.backend.schemas.auth import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
    UserPublic,
)
from mindweave.services.rate_limit import rate_limit

router = APIRouter(prefix="/auth", tags=["auth"])


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _personal_workspace_name(full_name: str) -> str:
    return f"{full_name}'s workspace"[:120]


def _user_agent(request: Request) -> str | None:
    agent = request.headers.get("user-agent", "").strip()
    return agent[:300] or None


def _session_expiry(settings: Settings) -> datetime:
    return datetime.now(UTC) + timedelta(days=settings.refresh_token_ttl_days)


def _invalid_credentials() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Incorrect email or password",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _invalid_refresh_token() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _issue_tokens(*, user: User, session: AuthSession, settings: Settings) -> TokenPair:
    """Rotate the session's refresh token and mint a matching access token."""
    refresh_token = generate_refresh_token()
    session.refresh_token_hash = hash_refresh_token(refresh_token)
    session.expires_at = _session_expiry(settings)
    access = create_access_token(user_id=user.id, session_id=session.id, settings=settings)
    return TokenPair(
        access_token=access.token,
        refresh_token=refresh_token,
        expires_in=access.expires_in,
    )


def _start_session(
    db: Session, *, user: User, settings: Settings, user_agent: str | None
) -> TokenPair:
    session = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        refresh_token_hash=uuid.uuid4().hex,  # replaced immediately in _issue_tokens
        expires_at=_session_expiry(settings),
        user_agent=user_agent,
    )
    db.add(session)
    return _issue_tokens(user=user, session=session, settings=settings)


@router.post(
    "/register",
    response_model=TokenPair,
    status_code=status.HTTP_201_CREATED,
    dependencies=[rate_limit("auth:register", max_requests=60, window_seconds=60)],
)
def register(
    payload: RegisterRequest, request: Request, db: DbSession, settings: AppSettings
) -> TokenPair:
    """Create an account and its personal workspace, and sign the user in."""
    email = normalize_email(str(payload.email))
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
    )
    db.add(user)
    db.flush()

    workspace = Workspace(name=_personal_workspace_name(payload.full_name), created_by_id=user.id)
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))

    tokens = _start_session(db, user=user, settings=settings, user_agent=_user_agent(request))
    try:
        db.commit()
    except IntegrityError as exc:  # concurrent registration with the same email
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc
    return tokens


@router.post(
    "/login",
    response_model=TokenPair,
    dependencies=[rate_limit("auth:login", max_requests=60, window_seconds=60)],
)
def login(
    payload: LoginRequest, request: Request, db: DbSession, settings: AppSettings
) -> TokenPair:
    email = normalize_email(str(payload.email))
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        # Equalise response timing with the found-user branch.
        verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise _invalid_credentials()
    if not verify_password(payload.password, user.password_hash):
        raise _invalid_credentials()
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="This account has been disabled"
        )
    tokens = _start_session(db, user=user, settings=settings, user_agent=_user_agent(request))
    db.commit()
    return tokens


@router.post("/refresh", response_model=TokenPair)
def refresh(
    payload: RefreshRequest, request: Request, db: DbSession, settings: AppSettings
) -> TokenPair:
    """Exchange a valid refresh token for a new token pair (refresh token rotation)."""
    session = db.scalar(
        select(AuthSession).where(
            AuthSession.refresh_token_hash == hash_refresh_token(payload.refresh_token)
        )
    )
    now = datetime.now(UTC)
    if session is None or session.revoked_at is not None or session.expires_at <= now:
        raise _invalid_refresh_token()
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise _invalid_refresh_token()
    session.last_used_at = now
    session.user_agent = _user_agent(request) or session.user_agent
    tokens = _issue_tokens(user=user, session=session, settings=settings)
    db.commit()
    return tokens


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(auth: CurrentAuth, db: DbSession) -> Response:
    """Revoke the current session. Outstanding access and refresh tokens stop working."""
    auth.session.revoked_at = datetime.now(UTC)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserPublic)
def read_me(auth: CurrentAuth) -> User:
    return auth.user
