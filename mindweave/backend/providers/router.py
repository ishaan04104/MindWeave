"""Workspace provider settings and chat execution."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from mindweave.backend.auth.dependencies import AppSettings, DbSession
from mindweave.backend.memory.service import (
    add_message,
    add_result_reference,
    create_thread,
    get_thread,
    maybe_remember,
    memory_prompt_block,
)
from mindweave.backend.models import ProviderCredential
from mindweave.backend.providers.service import (
    PROVIDER_SPECS,
    GuardrailBlockedError,
    ProviderError,
    complete,
    discover_models,
    resolve_config,
    stream_complete,
)
from mindweave.backend.schemas.memory import MessageCreate, ResultReferenceCreate, ThreadCreate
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
from mindweave.security.guardrails import scan_text
from mindweave.services.cache import build_cache_key, get_cached, set_cached
from mindweave.services.rate_limit import rate_limit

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


@router.get("/providers/{provider}/models", response_model=list[str])
def models(
    provider: ProviderKind, access: CanUseWorkspace, db: DbSession, settings: AppSettings
) -> list[str]:
    try:
        _, base_url, _, api_key = resolve_config(
            provider, _credential(db, access.workspace.id, access.user.id, provider), settings
        )
        return discover_models(provider, base_url=base_url, api_key=api_key)
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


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
            installed = discover_models(provider, base_url=base_url, api_key=api_key)
            if model not in installed and f"{model}:latest" not in installed:
                raise ProviderError(f"Model not installed. Run `ollama pull {model}`.")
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


@router.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[rate_limit("llm:chat", max_requests=30, window_seconds=60)],
)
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

    # Block high-severity injections BEFORE creating a thread so attack prompts never pollute logs.
    pre_scan = scan_text(request.message)
    if pre_scan.prompt_injection and pre_scan.severity == "high":
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.guardrail_blocked",
            outcome="denied",
            metadata={"findings": pre_scan.findings},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Blocked by guardrails: {', '.join(pre_scan.findings)}",
        )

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

    context = ""
    citations: list[ChatCitation] = []
    if request.include_context:
        from mindweave.backend.retrieval.service import get_or_create_rag_config, search

        try:
            rag_config = get_or_create_rag_config(db, access.workspace.id)
            chosen_strategy = request.retrieval_strategy or rag_config.retrieval_strategy
            retrieval = search(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                query=request.message,
                strategy=chosen_strategy,
                top_k=request.top_k if request.top_k is not None else rag_config.top_k,
                min_confidence=(
                    request.min_confidence
                    if request.min_confidence is not None
                    else rag_config.min_confidence
                ),
                storage_root=settings.storage_dir,
                settings=settings,
            )
            context = "\n\n".join(
                f"[{item.dataset_name}/{item.table_name}"
                f"{f' · {item.heading}' if item.heading else ''}"
                f" (conf {item.confidence:.2f})] {item.excerpt}"
                for item in retrieval.citations
            )
            citations = [
                ChatCitation(
                    dataset_name=item.dataset_name,
                    table_name=item.table_name,
                    excerpt=item.excerpt,
                    score=item.score,
                    confidence=item.confidence,
                    heading=item.heading,
                    lexical_score=item.lexical_score,
                    semantic_score=item.semantic_score,
                    citation_id=item.citation_id,
                )
                for item in retrieval.citations
            ]
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Workspace retrieval failed. Retry or turn off Search workspace for free chat."
                ),
            ) from exc

    # Guardrails: detect prompt injection / redact secrets before any model boundary.
    input_scan = scan_text(request.message)
    guardrail_warnings: list[str] = list(input_scan.findings)
    if not input_scan.safe:
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.prompt_guardrail",
            outcome="flagged",
            metadata={"severity": input_scan.severity, "findings": input_scan.findings},
        )
    safe_user_message = input_scan.sanitized_text

    # Scoped prompt caching (single-turn safe requests only; never crosses users/versions).
    cache_eligible = request.use_cache and not thread.messages and not input_scan.prompt_injection
    cache_key = build_cache_key(
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        namespace="chat",
        parts={
            "provider": provider.value,
            "model": model,
            "include_context": request.include_context,
            "strategy": request.retrieval_strategy or "default",
            "top_k": request.top_k,
            "message": safe_user_message,
        },
    )
    if cache_eligible:
        cached = get_cached(cache_key, redis_url=settings.redis_url)
        if isinstance(cached, dict) and isinstance(cached.get("content"), str):
            content = str(cached["content"])
            cached_citations = [ChatCitation.model_validate(c) for c in cached.get("citations", [])]
            add_message(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                thread_id=thread.id,
                request=MessageCreate(role="user", content=safe_user_message),
            )
            assistant_message = add_message(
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
                citations=cached_citations,
                cache_hit=True,
                guardrail_warnings=guardrail_warnings,
            )

    mem_block = memory_prompt_block(db, workspace_id=access.workspace.id, user_id=access.user.id)
    system_text = (
        "You are MindWeave, a careful workspace assistant. Use only the supplied "
        "workspace context when it is present. Say when the context is insufficient. "
        "Do not invent citations."
    )
    if mem_block:
        system_text = f"{system_text}\n\n{mem_block}"
    if context:
        system_text = f"{system_text}\n\nWORKSPACE CONTEXT:\n{context}"
    messages = [{"role": "system", "content": system_text}]
    messages.extend(
        {"role": message.role.value, "content": message.content}
        for message in thread.messages[-12:]
    )
    messages.append({"role": "user", "content": safe_user_message})
    try:
        raw_content = complete(
            provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            messages=messages,
        )
    except GuardrailBlockedError as exc:
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.guardrail_blocked",
            outcome="denied",
            metadata={"reason": str(exc)},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    output_scan = scan_text(raw_content)
    content = output_scan.sanitized_text
    if output_scan.data_leakage:
        guardrail_warnings.extend(output_scan.findings)
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.output_redacted",
            outcome="flagged",
            metadata={"findings": output_scan.findings},
        )
    if cache_eligible and not output_scan.data_leakage:
        set_cached(
            cache_key,
            {
                "content": content,
                "citations": [item.model_dump(mode="json") for item in citations],
            },
            namespace="chat",
            redis_url=settings.redis_url,
        )

    # Selective long-term memory: save ONLY explicit durable facts/preferences/definitions.
    maybe_remember(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        message=safe_user_message,
    )
    add_message(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=MessageCreate(role="user", content=safe_user_message),
    )
    assistant_message = add_message(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=MessageCreate(role="assistant", content=content),
    )
    add_result_reference(
        db,
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        thread_id=thread.id,
        request=ResultReferenceCreate(
            kind="chat",
            payload={
                "message_id": str(assistant_message.id),
                "provider": provider.value,
                "model": model,
                "citations": [item.model_dump(mode="json") for item in citations],
            },
        ),
    )
    return ChatResponse(
        thread_id=thread.id,
        provider=provider,
        model=model,
        content=content,
        citations=citations,
        cache_hit=False,
        guardrail_warnings=guardrail_warnings,
    )


def _sse(event: str, payload: dict[str, object]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


@router.post(
    "/chat/stream",
    dependencies=[rate_limit("llm:chat_stream", max_requests=30, window_seconds=60)],
)
def chat_stream(
    request: ChatRequest,
    access: CanUseWorkspace,
    db: DbSession,
    settings: AppSettings,
) -> StreamingResponse:
    """SSE streaming chat endpoint yielding ``meta``, ``delta``, ``done``, and ``error``."""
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

    # Block high-severity injections BEFORE creating a thread so attack prompts never pollute logs.
    pre_scan = scan_text(request.message)
    if pre_scan.prompt_injection and pre_scan.severity == "high":
        record_event(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            event_type="security.guardrail_blocked",
            outcome="denied",
            metadata={"findings": pre_scan.findings},
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Blocked by guardrails: {', '.join(pre_scan.findings)}",
        )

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

    context = ""
    citations: list[ChatCitation] = []
    if request.include_context:
        from mindweave.backend.retrieval.service import get_or_create_rag_config, search

        rag_config = get_or_create_rag_config(db, access.workspace.id)
        retrieval = search(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            query=request.message,
            strategy=request.retrieval_strategy or rag_config.retrieval_strategy,
            top_k=request.top_k if request.top_k is not None else rag_config.top_k,
            min_confidence=(
                request.min_confidence
                if request.min_confidence is not None
                else rag_config.min_confidence
            ),
            storage_root=settings.storage_dir,
            settings=settings,
        )
        context = "\n\n".join(
            f"[{i}] [{item.dataset_name}/{item.table_name}] {item.excerpt}"
            for i, item in enumerate(retrieval.citations, start=1)
        )
        citations = [
            ChatCitation(
                dataset_name=item.dataset_name,
                table_name=item.table_name,
                excerpt=item.excerpt,
                score=item.score,
                confidence=item.confidence,
                heading=item.heading,
                lexical_score=item.lexical_score,
                semantic_score=item.semantic_score,
                citation_id=item.citation_id,
            )
            for item in retrieval.citations
        ]

    input_scan = scan_text(request.message)
    safe_message = input_scan.sanitized_text
    mem_block = memory_prompt_block(db, workspace_id=access.workspace.id, user_id=access.user.id)
    sys_text = (
        "You are MindWeave, a careful workspace assistant. Use only supplied context when "
        "present. Do not invent citations."
    )
    if mem_block:
        sys_text = f"{sys_text}\n\n{mem_block}"
    if context:
        sys_text = f"{sys_text}\n\nWORKSPACE CONTEXT:\n{context}"
    messages = [{"role": "system", "content": sys_text}]
    messages.extend({"role": m.role.value, "content": m.content} for m in thread.messages[-12:])
    messages.append({"role": "user", "content": safe_message})

    def event_gen() -> Iterator[str]:
        yield _sse(
            "meta",
            {
                "thread_id": str(thread.id),
                "provider": provider.value,
                "model": model,
                "citations": [c.model_dump(mode="json") for c in citations],
                "guardrail_warnings": list(input_scan.findings),
            },
        )
        parts: list[str] = []
        try:
            for delta in stream_complete(
                provider,
                base_url=base_url,
                model=model,
                api_key=api_key,
                messages=messages,
            ):
                parts.append(delta)
                yield _sse("delta", {"text": delta})
        except GuardrailBlockedError as exc:
            record_event(
                db,
                workspace_id=access.workspace.id,
                user_id=access.user.id,
                event_type="security.guardrail_blocked",
                outcome="denied",
                metadata={"reason": str(exc)},
            )
            yield _sse("error", {"detail": str(exc)})
            return
        except ProviderError as exc:
            yield _sse("error", {"detail": str(exc)})
            return
        full_text = scan_text("".join(parts).strip()).sanitized_text
        maybe_remember(
            db, workspace_id=access.workspace.id, user_id=access.user.id, message=safe_message
        )
        add_message(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            thread_id=thread.id,
            request=MessageCreate(role="user", content=safe_message),
        )
        assistant_message = add_message(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            thread_id=thread.id,
            request=MessageCreate(role="assistant", content=full_text or "(empty response)"),
        )
        add_result_reference(
            db,
            workspace_id=access.workspace.id,
            user_id=access.user.id,
            thread_id=thread.id,
            request=ResultReferenceCreate(
                kind="chat",
                payload={
                    "message_id": str(assistant_message.id),
                    "provider": provider.value,
                    "model": model,
                    "citations": [c.model_dump(mode="json") for c in citations],
                },
            ),
        )
        yield _sse("done", {"content": full_text})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
