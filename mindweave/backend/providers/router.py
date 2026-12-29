"""Workspace provider settings and chat execution."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.memory.service import add_message, create_thread, get_thread
from mindweave.backend.models import ProviderCredential
from mindweave.backend.providers.service import (
    PROVIDER_SPECS,
    ProviderError,
    complete,
    resolve_config,
)
from mindweave.backend.schemas.memory import MessageCreate, ThreadCreate
from mindweave.backend.schemas.providers import (
    ChatCitation,
    ChatRequest,
    ChatResponse,
    ProviderConfigRequest,
    ProviderPublic,
    ProviderTestResponse,
)
from mindweave.backend.security.service import record_event
from mindweave.gateway.models import ProviderKind
from mindweave.security.access import Permission, WorkspaceAccess, require_permission

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["providers", "chat"])
CanUseWorkspace = Annotated[WorkspaceAccess, Depends(require_permission(Permission.DATASETS_READ))]


def _credential(
    db: DbSession, workspace_id: UUID, user_id: UUID, provider: ProviderKind
) -> ProviderCredential | None:
    return db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.workspace_id == workspace_id,
            ProviderCredential.user_id == user_id,
            ProviderCredential.provider == provider.value,
        )
    )


@router.get("/providers", response_model=list[ProviderPublic])
def list_providers(access: CanUseWorkspace, db: DbSession) -> list[ProviderPublic]:
    result: list[ProviderPublic] = []
    for provider, spec in PROVIDER_SPECS.items():
        credential = _credential(db, access.workspace.id, access.user.id, provider)
        result.append(
            ProviderPublic(
                provider=provider,
                configured=credential is not None or not spec.requires_api_key,
                enabled=credential.enabled if credential else provider is ProviderKind.OLLAMA,
                model=credential.model if credential else spec.default_model,
                base_url=credential.base_url or spec.default_url
                if credential
                else spec.default_url,
                requires_api_key=spec.requires_api_key,
                models=list(spec.models),
            )
        )
    return result


@router.put("/providers/{provider}", response_model=ProviderPublic)
def save_provider(
    provider: ProviderKind,
    payload: ProviderConfigRequest,
    access: CanUseWorkspace,
    db: DbSession,
    settings: AppSettings,
) -> ProviderPublic:
    spec = PROVIDER_SPECS[provider]
    credential = _credential(db, access.workspace.id, access.user.id, provider)
    if credential is None:
        credential = ProviderCredential(
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            provider=provider.value,
            model=payload.model or spec.default_model,
            base_url=payload.base_url or spec.default_url,
            enabled=payload.enabled,
        )
        db.add(credential)
    else:
        if payload.model is not None:
            credential.model = payload.model
        if payload.base_url is not None:
            credential.base_url = payload.base_url
        credential.enabled = payload.enabled
    if payload.api_key is not None:
        from mindweave.security.credentials import encrypt_secret

        credential.encrypted_api_key = encrypt_secret(payload.api_key, settings)
    db.commit()
    record_event(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        event_type="provider.configured",
        outcome="allowed",
        metadata={"provider": provider.value, "enabled": payload.enabled},
    )
    return ProviderPublic(
        provider=provider,
        configured=True,
        enabled=credential.enabled,
        model=credential.model,
        base_url=credential.base_url or spec.default_url,
        requires_api_key=spec.requires_api_key,
        models=list(spec.models),
    )


@router.post("/providers/{provider}/test", response_model=ProviderTestResponse)
def test_provider(
    provider: ProviderKind,
    access: CanUseWorkspace,
    db: DbSession,
    settings: AppSettings,
) -> ProviderTestResponse:
    credential = _credential(db, access.workspace.id, access.user.id, provider)
    spec = PROVIDER_SPECS[provider]
    try:
        spec, base_url, model, api_key = resolve_config(provider, credential, settings)
        if provider is ProviderKind.OLLAMA:
            with httpx.Client(timeout=httpx.Timeout(8.0)) as client:
                response = client.get(f"{base_url}/api/tags")
                response.raise_for_status()
            return ProviderTestResponse(
                provider=provider, ok=True, message="Ollama is reachable", model=model
            )
        complete(
            provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            messages=[{"role": "user", "content": "Reply with OK."}],
        )
        return ProviderTestResponse(
            provider=provider, ok=True, message="Provider responded", model=model
        )
    except (ProviderError, httpx.HTTPError) as exc:
        return ProviderTestResponse(
            provider=provider,
            ok=False,
            message=str(exc),
            model=credential.model if credential else spec.default_model,
        )


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    access: CanUseWorkspace,
    db: DbSession,
    settings: AppSettings,
) -> ChatResponse:
    provider = request.provider or ProviderKind.OLLAMA
    if request.local_only and provider is not ProviderKind.OLLAMA:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Local-only chat can only use Ollama",
        )
    credential = _credential(db, access.workspace.id, access.user.id, provider)
    try:
        _spec, base_url, model, api_key = resolve_config(
            provider, credential, settings, request.model
        )
    except ProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc

    if request.thread_id is None:
        thread = create_thread(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            request=ThreadCreate(title=request.message[:200]),
        )
    else:
        try:
            thread = get_thread(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                thread_id=request.thread_id,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found"
            ) from exc

    add_message(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=MessageCreate(role="user", content=request.message),
    )
    context = ""
    citations: list[ChatCitation] = []
    if request.include_context:
        from mindweave.backend.retrieval.service import search

        try:
            retrieval = search(
                db,
                workspace_id=access.workspace.id,
                query=request.message,
                strategy="auto",
                top_k=5,
                storage_root=settings.storage_dir,
                settings=settings,
            )
            context = "\n\n".join(
                f"[{item.dataset_name}/{item.table_name}] {item.excerpt}"
                for item in retrieval.citations
            )
            citations = [
                ChatCitation(
                    dataset_name=item.dataset_name,
                    table_name=item.table_name,
                    excerpt=item.excerpt,
                    score=item.score,
                    citation_id=item.citation_id,
                )
                for item in retrieval.citations
            ]
        except Exception:
            context = ""

    messages = [
        {
            "role": "system",
            "content": (
                "You are MindWeave, a careful workspace assistant. Use only the supplied "
                "workspace context when it is present. Say when the context is insufficient. "
                "Do not invent citations.\n\nWORKSPACE CONTEXT:\n" + context
            ),
        }
    ]
    messages.extend(
        {"role": message.role.value, "content": message.content}
        for message in thread.messages[-12:]
    )
    messages.append({"role": "user", "content": request.message})
    try:
        content = complete(
            provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            messages=messages,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    add_message(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=MessageCreate(role="assistant", content=content),
    )
    return ChatResponse(
        thread_id=thread.id,
        provider=provider,
        model=model,
        content=content,
        citations=citations,
    )
