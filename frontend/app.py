"""MindWeave's local Streamlit front end for the API.

Sign in, pick a workspace, upload datasets, inspect relationships, run local
retrieval, plan agent routes, execute validated analytics, and inspect security
events. Everything runs locally on the 8 GB target machine.

Run with ``make ui`` (or ``.venv/bin/streamlit run frontend/app.py``). The API
base URL defaults to ``http://127.0.0.1:8000/api/v1`` and can be overridden
with ``MINDWEAVE_API_URL``.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import suppress
from typing import Any

import httpx
import streamlit as st

DEFAULT_API_URL = "http://127.0.0.1:8000/api/v1"
JOIN_TYPES = ["left", "inner", "right", "full"]
STATUS_ORDER = {"proposed": 0, "approved": 1, "rejected": 2}
_MARKDOWN_SPECIALS = re.compile(r"([\\`*_{}\[\]()#+\-.!|>])")


# ---------------------------------------------------------------------------
# API client
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """An error response from the MindWeave API."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip() or f"HTTP {response.status_code}"
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):
            messages: list[str] = []
            for item in detail:
                if isinstance(item, dict):
                    location = ".".join(str(part) for part in item.get("loc", []) if part != "body")
                    message = str(item.get("msg", "invalid value"))
                    messages.append(f"{location}: {message}" if location else message)
                else:
                    messages.append(str(item))
            return "; ".join(messages)
    return str(payload)


class ApiClient:
    """Thin ``httpx`` wrapper handling bearer tokens, refresh and JSON decoding."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(timeout=httpx.Timeout(60.0, connect=5.0))

    def raw(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        refresh: Any = None,
        **kwargs: Any,
    ) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"
        url = f"{self.base_url}{path}"
        response = self._http.request(method, url, headers=headers, **kwargs)
        if response.status_code == 401 and refresh is not None:
            tokens = refresh()
            if tokens:
                headers["Authorization"] = f"Bearer {tokens['access_token']}"
                response = self._http.request(method, url, headers=headers, **kwargs)
        if response.status_code >= 400:
            raise ApiError(response.status_code, _error_detail(response))
        if response.status_code == 204 or not response.content:
            return None
        if response.headers.get("content-type", "").startswith("application/json"):
            return response.json()
        return response.text


def _md(text: str) -> str:
    """Escape user-supplied names so they render literally inside Markdown."""
    return _MARKDOWN_SPECIALS.sub(r"\\\1", text)


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------


def _client() -> ApiClient:
    return ApiClient(os.environ.get("MINDWEAVE_API_URL", DEFAULT_API_URL))


def _flash(level: str, message: str) -> None:
    st.session_state.flash = (level, message)


def _show_flash() -> None:
    flash = st.session_state.pop("flash", None)
    if flash is None:
        return
    level, message = flash
    display = {
        "success": st.success,
        "error": st.error,
        "warning": st.warning,
        "info": st.info,
    }.get(level, st.info)
    display(message)


def _clear_session(client: ApiClient) -> None:
    with suppress(ApiError):
        _api(client, "POST", "/auth/logout")
    # ``workspace_selector`` is a live widget key here; it is cleared before the
    # selectbox is recreated on the next sign-in instead.
    for key in (
        "tokens",
        "path_plan",
        "key_builder",
        "_active_workspace",
        "current_page",
    ):
        st.session_state.pop(key, None)


def _refresh_tokens(client: ApiClient) -> dict[str, Any] | None:
    tokens = st.session_state.get("tokens")
    if not tokens:
        return None
    try:
        refreshed = client.raw(
            "POST", "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
    except ApiError:
        return None
    st.session_state.tokens = refreshed
    result: dict[str, Any] = refreshed
    return result


def _api(client: ApiClient, method: str, path: str, *, auth: bool = True, **kwargs: Any) -> Any:
    tokens = st.session_state.get("tokens") if auth else None
    if auth and not tokens:
        raise ApiError(401, "Not signed in")
    try:
        return client.raw(
            method,
            path,
            token=tokens["access_token"] if tokens else None,
            refresh=(lambda: _refresh_tokens(client)) if auth else None,
            **kwargs,
        )
    except ApiError as exc:
        if auth and exc.status_code == 401:
            st.session_state.pop("tokens", None)
            _flash("warning", "Your session expired. Please sign in again.")
            st.rerun()
        raise


def _complete_login(tokens: dict[str, Any]) -> None:
    st.session_state.tokens = tokens
    for key in (
        "workspace_selector",
        "path_plan",
        "key_builder",
        "_active_workspace",
        "current_page",
    ):
        st.session_state.pop(key, None)
    st.rerun()


NAVIGATION = (
    ("Workspace", ("Home", "Chat", "Content Hub", "Knowledge")),
    ("Build", ("Data sources", "Agents", "Workflows", "Playground")),
    ("Operate", ("Runs", "Models & APIs", "Settings")),
)


def _render_brand() -> None:
    st.markdown("## ◈ MindWeave")
    st.caption("Your workspace for connected knowledge")


def _render_navigation(
    me: dict[str, Any], workspaces: list[dict[str, Any]], client: ApiClient
) -> tuple[str, str, dict[str, Any]]:
    by_id = {workspace["id"]: workspace for workspace in workspaces}
    with st.sidebar:
        _render_brand()
        st.divider()
        if st.session_state.get("workspace_selector") not in by_id:
            st.session_state.pop("workspace_selector", None)
        workspace_id = st.selectbox(
            "Workspace",
            list(by_id),
            format_func=lambda wid: f"{by_id[wid]['name']}",
            key="workspace_selector",
        )
        workspace = by_id[workspace_id]
        st.caption(f"{me['full_name']} · {workspace['role']}")
        st.divider()
        current = st.session_state.get("current_page", "Home")
        for group, pages in NAVIGATION:
            st.caption(group.upper())
            for page in pages:
                if st.button(
                    page,
                    key=f"nav_{page}",
                    type="primary" if page == current else "tertiary",
                    width="stretch",
                    icon={
                        "Home": ":material/home:",
                        "Chat": ":material/chat_bubble:",
                        "Content Hub": ":material/folder_open:",
                        "Knowledge": ":material/auto_awesome:",
                        "Data sources": ":material/database:",
                        "Agents": ":material/robot_2:",
                        "Workflows": ":material/account_tree:",
                        "Playground": ":material/science:",
                        "Runs": ":material/history:",
                        "Models & APIs": ":material/api:",
                        "Settings": ":material/settings:",
                    }.get(page),
                ):
                    st.session_state.current_page = page
                    st.rerun()
        st.divider()
        st.caption(f"Connected to `{client.base_url}`")
        if st.button("Sign out", key="sign_out_button", width="stretch"):
            _clear_session(client)
            st.rerun()
    return workspace_id, st.session_state.get("current_page", "Home"), workspace


def _page_header(title: str, description: str, *, action: str | None = None) -> bool:
    left, right = st.columns([3, 1], vertical_alignment="bottom")
    with left:
        st.title(title, anchor=False)
        st.caption(description)
    if action:
        return right.button(action, type="primary", width="stretch")
    return False


def _load_graph(client: ApiClient, workspace_id: str) -> dict[str, Any] | None:
    try:
        return _api(client, "GET", f"/workspaces/{workspace_id}/schema-graph")
    except ApiError as exc:
        st.error(exc.detail)
        return None


def _render_home(client: ApiClient, workspace_id: str, workspace: dict[str, Any]) -> None:
    _page_header(
        f"Good to see you, {workspace.get('name', 'there')}",
        "A clear view of your workspace and the next useful action.",
    )
    try:
        datasets = _api(client, "GET", f"/workspaces/{workspace_id}/datasets")
        threads = _api(client, "GET", f"/workspaces/{workspace_id}/threads")
        graph = _api(client, "GET", f"/workspaces/{workspace_id}/schema-graph")
    except ApiError as exc:
        st.error(exc.detail)
        return

    with st.container(horizontal=True):
        st.metric("Data sources", len(datasets), border=True)
        st.metric("Tables connected", graph["node_count"], border=True)
        st.metric("Relationships", graph["edge_count"], border=True)
        st.metric("Conversations", len(threads), border=True)

    st.subheader("Start here", anchor=False)
    cards = st.columns(3)
    with cards[0], st.container(border=True):
        st.markdown("### Upload knowledge")
        st.caption("Bring in a CSV, workbook, or PDF and make it searchable.")
        if st.button("Open data sources", key="home_sources", width="stretch"):
            st.session_state.current_page = "Data sources"
            st.rerun()
    with cards[1], st.container(border=True):
        st.markdown("### Ask your workspace")
        st.caption("Search indexed content with citations and a persistent thread.")
        if st.button("Open chat", key="home_chat", width="stretch", type="primary"):
            st.session_state.current_page = "Chat"
            st.rerun()
    with cards[2], st.container(border=True):
        st.markdown("### Explore relationships")
        st.caption("Review discovered keys, joins, and schema connections.")
        if st.button("Open content hub", key="home_hub", width="stretch"):
            st.session_state.current_page = "Content Hub"
            st.rerun()

    st.subheader("Recent conversations", anchor=False)
    if threads:
        st.dataframe(
            [
                {
                    "Title": thread["title"],
                    "Updated": thread["updated_at"],
                    "Created": thread["created_at"],
                }
                for thread in threads[:5]
            ],
            hide_index=True,
            width="stretch",
        )
    else:
        with st.container(border=True):
            st.info("No conversations yet. Open Chat to start your first thread.")


def _render_content_hub(
    client: ApiClient, workspace_id: str, can_review: bool, can_write: bool
) -> None:
    _page_header(
        "Content Hub",
        "Browse the structure of your workspace and the content available to agents.",
    )
    graph = _load_graph(client, workspace_id)
    if graph is None:
        return
    graph_tab, relationships_tab, paths_tab = st.tabs(["Overview", "Relationships", "Join paths"])
    with graph_tab:
        _render_graph_tab(client, workspace_id, graph, can_write)
    with relationships_tab:
        _render_relationships_tab(client, workspace_id, graph, can_review)
    with paths_tab:
        _render_paths_tab(client, workspace_id, graph)


def _render_data_sources(
    client: ApiClient, workspace_id: str, can_review: bool, can_write: bool
) -> None:
    _page_header(
        "Data sources",
        "Connect files and datasets. New versions are profiled before they become available.",
    )
    _render_data_tab(client, workspace_id, can_review, can_write)


def _render_knowledge(client: ApiClient, workspace_id: str, datasets: list[dict[str, Any]]) -> None:
    _page_header(
        "Knowledge",
        "Search your indexed workspace with transparent, permission-checked citations.",
    )
    _render_rag_tab(client, workspace_id, datasets)


def _render_setup_page(title: str, description: str, items: list[tuple[str, str]]) -> None:
    _page_header(title, description)
    with st.container(border=True):
        st.markdown("### This area is ready for configuration")
        st.caption(
            "The workspace shell is in place. The capabilities below are reserved for "
            "the next provider-backed implementation."
        )
        for label, detail in items:
            st.markdown(f"**{label}**  \n{detail}")
            st.divider()
        st.info(
            "Nothing is running in the background and no placeholder action is "
            "pretending to execute."
        )


def _render_runs(client: ApiClient, workspace_id: str, can_review: bool) -> None:
    _page_header("Runs", "Review recent workspace activity, conversations, and security events.")
    try:
        threads = _api(client, "GET", f"/workspaces/{workspace_id}/threads")
    except ApiError as exc:
        st.error(exc.detail)
        threads = []
    with st.container(border=True):
        st.subheader("Conversation history", anchor=False)
        if threads:
            st.dataframe(
                [
                    {"Title": t["title"], "Updated": t["updated_at"], "Created": t["created_at"]}
                    for t in threads
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.info("No runs or conversations have been recorded.")
    if can_review:
        _render_security_tab(client, workspace_id, can_review)


def _render_settings(workspace: dict[str, Any], client: ApiClient) -> None:
    _page_header("Settings", "Workspace identity, access, and local connection details.")
    with st.container(border=True):
        st.subheader("Workspace", anchor=False)
        st.write(f"**Name:** {workspace['name']}")
        st.write(f"**Your role:** {workspace['role']}")
        st.write(f"**API endpoint:** `{client.base_url}`")
        st.caption("Workspace membership and billing controls will be added in a later phase.")


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def _render_auth(client: ApiClient) -> None:
    st.title("MindWeave")
    st.caption("Documents, spreadsheets and databases with reviewable relationships.")
    login_tab, register_tab = st.tabs(["Sign in", "Create account"])

    with login_tab:
        with st.form("login_form"):
            email = st.text_input("Email", key="login_email", placeholder="owner@example.com")
            password = st.text_input("Password", type="password", key="login_password")
            login = st.form_submit_button("Sign in", type="primary")
        if login:
            try:
                tokens = _api(
                    client,
                    "POST",
                    "/auth/login",
                    auth=False,
                    json={"email": email, "password": password},
                )
            except ApiError as exc:
                st.error(exc.detail)
            else:
                _complete_login(tokens)

    with register_tab:
        with st.form("register_form"):
            full_name = st.text_input("Full name", key="register_name")
            new_email = st.text_input("Email", key="register_email")
            new_password = st.text_input(
                "Password",
                type="password",
                key="register_password",
                help="At least 10 characters with at least one letter and one digit.",
            )
            register = st.form_submit_button("Create account", type="primary")
        if register:
            try:
                tokens = _api(
                    client,
                    "POST",
                    "/auth/register",
                    auth=False,
                    json={
                        "email": new_email,
                        "password": new_password,
                        "full_name": full_name,
                    },
                )
            except ApiError as exc:
                st.error(exc.detail)
            else:
                _complete_login(tokens)


# ---------------------------------------------------------------------------
# Schema graph tab
# ---------------------------------------------------------------------------


def _render_graph_tab(
    client: ApiClient, workspace_id: str, graph: dict[str, Any], can_write: bool
) -> None:
    metrics = st.columns(6)
    metrics[0].metric("Tables", graph["node_count"])
    metrics[1].metric("Relationships", graph["edge_count"])
    metrics[2].metric("Proposed", graph["proposed_count"])
    metrics[3].metric("Approved", graph["approved_count"])
    metrics[4].metric("Rejected", graph["rejected_count"])
    metrics[5].metric("Ambiguous", graph["ambiguous_count"])

    action_col, download_col, _spacer = st.columns([1.3, 1, 2.7])
    clicked = action_col.button(
        "Rediscover relationships",
        disabled=not can_write,
        help=(
            "Rescan active tables for new candidate joins. Existing decisions are kept."
            if can_write
            else "Members and admins can run discovery."
        ),
        key="discover_button",
    )
    if clicked:
        try:
            result = _api(client, "POST", f"/workspaces/{workspace_id}/relationships/discover")
        except ApiError as exc:
            st.error(exc.detail)
        else:
            _flash(
                "success",
                f"Discovery finished: {result['created']} new candidate(s), "
                f"{result['total']} total, {result['ambiguous']} ambiguous.",
            )
            st.rerun()

    svg = _api(client, "GET", f"/workspaces/{workspace_id}/schema-graph/render")
    download_col.download_button(
        "Download SVG",
        data=svg.encode("utf-8"),
        file_name="schema-graph.svg",
        mime="image/svg+xml",
        key="download_svg",
    )
    # The SVG is generated by the MindWeave API with all user text XML-escaped.
    st.iframe(
        '<div style="width:100%;height:100%;overflow:auto">' + svg + "</div>",
        height=640,
        alt="Interactive workspace schema graph",
    )

    if not graph["nodes"]:
        st.info(
            "No active tables yet. Create a dataset and upload a workbook, CSV or "
            "PDF in the Data & uploads tab."
        )
        return
    st.subheader("Tables")
    rows = [
        {
            "Table": node["label"],
            "Version": node["version"],
            "Rows": node["row_count"],
            "Columns": node["column_count"],
            "Approved keys": "; ".join(" + ".join(key["columns"]) for key in node["approved_keys"])
            or "—",
            "Candidate keys": "; ".join(
                " + ".join(candidate) for candidate in node["candidate_keys"]
            )
            or "—",
        }
        for node in graph["nodes"]
    ]
    st.dataframe(rows, hide_index=True)


# ---------------------------------------------------------------------------
# Keys tab
# ---------------------------------------------------------------------------


def _submit_key(client: ApiClient, workspace_id: str, table_id: str, columns: list[str]) -> bool:
    try:
        _api(
            client,
            "POST",
            f"/workspaces/{workspace_id}/keys",
            json={"table_id": table_id, "columns": columns},
        )
    except ApiError as exc:
        st.error(exc.detail)
        return False
    _flash("success", f"Approved key: {' + '.join(columns)}.")
    return True


def _render_keys_tab(
    client: ApiClient, workspace_id: str, graph: dict[str, Any], can_review: bool
) -> None:
    st.caption(
        "Declared keys are stored as ordered column tuples and revalidated against the "
        "table's stored data before they are approved."
    )
    nodes = graph["nodes"]
    if not nodes:
        st.info("Upload a dataset version to see tables and approve keys.")
        return
    by_id = {node["table_id"]: node for node in nodes}
    labels = {node["table_id"]: f"{node['label']} (v{node['version']})" for node in nodes}
    table_id = st.selectbox(
        "Table", list(labels), format_func=labels.get, key="keys_table_selector"
    )
    node = by_id[table_id]
    column_names = [column["name"] for column in node["columns"]]

    approved_col, candidate_col = st.columns(2)
    with approved_col:
        st.subheader("Approved keys")
        if not node["approved_keys"]:
            st.write("No approved keys yet.")
        for key in node["approved_keys"]:
            label = " + ".join(key["columns"])
            kind = "composite" if len(key["columns"]) > 1 else "single column"
            row = st.columns([4, 1])
            approved_on = str(key["approved_at"])[:10]
            row[0].markdown(f"**{_md(label)}**  \n{kind} · approved {approved_on}")
            if can_review and row[1].button("Revoke", key=f"revoke_key_{key['id']}"):
                try:
                    _api(client, "DELETE", f"/workspaces/{workspace_id}/keys/{key['id']}")
                except ApiError as exc:
                    st.error(exc.detail)
                else:
                    _flash("success", f"Revoked key {label}.")
                    st.rerun()
        if not can_review:
            st.caption("Only owners and admins can approve or revoke keys.")

    with candidate_col:
        st.subheader("Candidate keys & approval")
        candidates = node["candidate_keys"]
        if candidates:
            st.caption(
                "Single columns profiled as unique and non-null. Approval revalidates "
                "them against the stored data."
            )
            for candidate in candidates:
                label = " + ".join(candidate)
                row = st.columns([4, 1])
                row[0].markdown(f"Candidate: **{_md(label)}**")
                button_key = f"approve_candidate_{table_id}_{'_'.join(candidate)}"
                if (
                    can_review
                    and row[1].button("Approve", key=button_key)
                    and _submit_key(client, workspace_id, table_id, list(candidate))
                ):
                    st.rerun()
        else:
            st.caption("No single-column candidates remain for this table.")

        st.divider()
        st.markdown("**Approve a key (ordered tuple)**")
        st.caption(
            "Add columns in key order. A composite key is valid only when the whole "
            "tuple has no nulls and no duplicate rows in the data."
        )
        builders: dict[str, list[str]] = st.session_state.setdefault("key_builder", {})
        builder = [name for name in builders.get(table_id, []) if name in column_names]
        builders[table_id] = builder

        remaining = [name for name in column_names if name not in builder]
        if remaining:
            pick_col, spacer_col, add_col = st.columns([3, 0.4, 1])
            choice = pick_col.selectbox("Column", remaining, key=f"key_column_pick_{table_id}")
            spacer_col.write("")
            if add_col.button(
                "Add column",
                key=f"key_add_{table_id}",
                disabled=not can_review or len(builder) >= 16,
            ):
                builder.append(choice)
                builders[table_id] = builder
                st.rerun()
        else:
            st.caption("All columns are already in the key tuple.")

        if builder:
            st.markdown("Key tuple: **" + _md(" + ".join(builder)) + "**")
            button_cols = st.columns(3)
            if button_cols[0].button(
                "Approve key",
                key=f"key_approve_{table_id}",
                type="primary",
                disabled=not can_review,
            ) and _submit_key(client, workspace_id, table_id, list(builder)):
                st.session_state.key_builder[table_id] = []
                st.rerun()
            if button_cols[1].button(
                "Remove last", key=f"key_remove_{table_id}", disabled=not can_review
            ):
                builder.pop()
                builders[table_id] = builder
                st.rerun()
            if button_cols[2].button("Clear", key=f"key_clear_{table_id}", disabled=not can_review):
                builders[table_id] = []
                st.rerun()


# ---------------------------------------------------------------------------
# Relationships tab
# ---------------------------------------------------------------------------


def _render_evidence(evidence: dict[str, Any]) -> None:
    if not evidence:
        st.caption("No evidence recorded for this relationship.")
        return
    overlap = evidence.get("overlap_fraction")
    overlap_text = f"{float(overlap) * 100:.1f}%" if overlap is not None else "—"
    metrics = st.columns(5)
    metrics[0].metric("Score", f"{float(evidence.get('score', 0.0)):.2f}")
    metrics[1].metric("Overlap", overlap_text)
    metrics[2].metric("Matched keys", evidence.get("matched_source_distinct", "—"))
    metrics[3].metric("Unmatched keys", evidence.get("unmatched_source_distinct", "—"))
    metrics[4].metric("Target unique", "yes" if evidence.get("target_unique") else "no")

    source_line = (
        f"Source: {evidence.get('source_rows', '—')} rows, "
        f"{evidence.get('source_non_null', '—')} non-null, "
        f"{evidence.get('source_null', '—')} null, "
        f"{evidence.get('source_distinct', '—')} distinct, "
        f"{evidence.get('source_duplicate_count', '—')} duplicate row(s); matched "
        f"{evidence.get('matched_source_rows', '—')} row(s), unmatched "
        f"{evidence.get('unmatched_source_rows', '—')} row(s)."
    )
    target_line = (
        f"Target: {evidence.get('target_rows', '—')} rows, "
        f"{evidence.get('target_non_null', '—')} non-null, "
        f"{evidence.get('target_null', '—')} null, "
        f"{evidence.get('target_distinct', '—')} distinct, "
        f"{evidence.get('target_duplicate_count', '—')} duplicate row(s); unique: "
        f"{evidence.get('target_unique', '—')}."
    )
    match_line = (
        f"Name match: {evidence.get('name_match', '—')} "
        f"({evidence.get('name_score', '—')}); types: "
        f"{evidence.get('source_type', '—')} → {evidence.get('target_type', '—')}."
    )
    st.markdown("  \n".join([source_line, target_line, match_line]))
    if evidence.get("values_masked"):
        st.caption(
            "Example values are masked (***) because at least one column is sensitive "
            "or needs review."
        )
    unmatched = evidence.get("unmatched_examples") or []
    duplicates = evidence.get("duplicate_examples") or []
    if unmatched:
        st.text("Unmatched source examples: " + ", ".join(str(value) for value in unmatched))
    if duplicates:
        st.text("Duplicate target examples: " + ", ".join(str(value) for value in duplicates))


def _render_review_controls(client: ApiClient, workspace_id: str, rel: dict[str, Any]) -> None:
    current_join = rel["join_type"] if rel["join_type"] in JOIN_TYPES else "left"
    cols = st.columns([1.1, 2.4, 0.9, 0.9])
    join_type = cols[0].selectbox(
        "Join type",
        JOIN_TYPES,
        index=JOIN_TYPES.index(current_join),
        key=f"join_type_{rel['id']}",
    )
    note = cols[1].text_input(
        "Decision note",
        key=f"note_{rel['id']}",
        max_chars=500,
        placeholder="Why this join is approved or rejected",
    )
    approve = cols[2].button("Approve", key=f"approve_{rel['id']}", type="primary")
    reject = cols[3].button("Reject", key=f"reject_{rel['id']}")
    if approve:
        payload: dict[str, Any] = {
            "decision": "approve",
            "join_type": join_type,
            "note": note or None,
        }
    elif reject:
        payload = {"decision": "reject", "note": note or None}
    else:
        return
    try:
        _api(
            client,
            "POST",
            f"/workspaces/{workspace_id}/relationships/{rel['id']}/review",
            json=payload,
        )
    except ApiError as exc:
        st.error(exc.detail)
    else:
        past_tense = "approved" if approve else "rejected"
        _flash("success", f"Relationship {past_tense}.")
        st.rerun()


def _render_relationship_card(
    client: ApiClient, workspace_id: str, rel: dict[str, Any], can_review: bool
) -> None:
    status = rel["status"]
    with st.container(border=True):
        st.markdown(f"**{_md(rel['from_label'])}** → **{_md(rel['to_label'])}**")
        badges = [
            status,
            rel["cardinality"],
            f"{rel['join_type']} join",
            f"score {float(rel['score']):.2f}",
        ]
        if rel["ambiguous"] and status != "rejected":
            badges.append("AMBIGUOUS")
        st.caption(" · ".join(badges) + f" · v{rel['from_version']} → v{rel['to_version']}")
        if rel["ambiguous"] and status != "rejected":
            st.warning(
                "Ambiguous candidate — "
                + (rel["ambiguity_reason"] or "several candidate targets match.")
            )
        if rel["decided_at"]:
            decided = str(rel["decided_at"])[:19].replace("T", " ")
            note = f" · note: {rel['decision_note']}" if rel["decision_note"] else ""
            st.caption(f"Last decided {decided} UTC{note}")
        with st.expander("Evidence", expanded=rel["ambiguous"] and status != "rejected"):
            _render_evidence(rel.get("evidence") or {})
        if can_review:
            _render_review_controls(client, workspace_id, rel)
        else:
            st.caption("Only owners and admins can approve or reject relationships.")


def _render_relationships_tab(
    client: ApiClient, workspace_id: str, graph: dict[str, Any], can_review: bool
) -> None:
    relationships = sorted(
        graph["relationships"],
        key=lambda rel: (
            STATUS_ORDER.get(rel["status"], 9),
            not rel["ambiguous"],
            rel["from_label"],
            rel["to_label"],
            rel["id"],
        ),
    )
    if not relationships:
        st.info(
            "No relationships yet. Upload tables that share a key, or press "
            "Rediscover relationships in the Schema graph tab."
        )
        return
    counts = {
        status: sum(1 for rel in relationships if rel["status"] == status)
        for status in ("proposed", "approved", "rejected")
    }
    options = ["all", "proposed", "approved", "rejected"]
    labels = {
        "all": f"All ({len(relationships)})",
        "proposed": f"Proposed ({counts['proposed']})",
        "approved": f"Approved ({counts['approved']})",
        "rejected": f"Rejected ({counts['rejected']})",
    }
    choice = st.radio(
        "Show", options, format_func=labels.get, horizontal=True, key="relationship_filter"
    )
    visible = [rel for rel in relationships if choice == "all" or rel["status"] == choice]
    if not visible:
        st.info("No relationships match this filter.")
        return
    for rel in visible:
        _render_relationship_card(client, workspace_id, rel, can_review)


# ---------------------------------------------------------------------------
# Join paths tab
# ---------------------------------------------------------------------------


def _render_paths_tab(client: ApiClient, workspace_id: str, graph: dict[str, Any]) -> None:
    nodes = graph["nodes"]
    if len(nodes) < 2:
        st.info("Upload at least two tables to plan an approved join path.")
        return
    label_by_id = {node["table_id"]: node["label"] for node in nodes}
    labels = {node["table_id"]: f"{node['label']} (v{node['version']})" for node in nodes}
    table_ids = list(labels)

    cols = st.columns(2)
    source_id = cols[0].selectbox(
        "From table", table_ids, format_func=labels.get, key="path_source"
    )
    saved_target = st.session_state.get("path_target")
    if saved_target in table_ids and saved_target != source_id:
        target_index = table_ids.index(saved_target)
    else:
        target_index = 1 if table_ids[1] != source_id else 0
    target_id = cols[1].selectbox(
        "To table",
        table_ids,
        index=target_index,
        format_func=labels.get,
        key="path_target",
    )

    if st.button("Find approved path", type="primary", key="find_path_button"):
        try:
            plan = _api(
                client,
                "GET",
                f"/workspaces/{workspace_id}/join-paths",
                params={"source_table_id": source_id, "target_table_id": target_id},
            )
        except ApiError as exc:
            st.error(exc.detail)
        else:
            st.session_state.path_plan = {
                "workspace_id": workspace_id,
                "source_id": source_id,
                "target_id": target_id,
                "plan": plan,
            }

    saved = st.session_state.get("path_plan")
    if not saved or (
        (saved["workspace_id"], saved["source_id"], saved["target_id"])
        != (workspace_id, source_id, target_id)
    ):
        st.caption(
            "Only approved relationships are used. The shortest path wins; equally "
            "short alternatives are reported as ambiguous, and unbounded "
            "many-to-many joins are rejected."
        )
        return

    plan = saved["plan"]
    status = plan["status"]
    if status == "resolved":
        st.success("Resolved: one approved join path.")
    elif status == "ambiguous":
        st.warning(
            plan["reason"]
            or "Several approved join paths have the same length — ask which one is meant."
        )
    elif status == "rejected":
        st.error(plan["reason"] or "Unbounded many-to-many join rejected.")
    else:
        st.info(plan["reason"] or "No approved join path connects these tables.")
    if plan["reason"] and status in {"resolved", "none"}:
        st.caption(plan["reason"])

    for index, path in enumerate(plan["paths"], start=1):
        st.markdown(f"**Path {index}**")
        if not path["steps"]:
            st.write("Same table — no join needed.")
            continue
        for step in path["steps"]:
            source_label = label_by_id.get(step["source_table_id"], step["source_table_id"])
            target_label = label_by_id.get(step["target_table_id"], step["target_table_id"])
            source_cols = ", ".join(step["source_columns"])
            target_cols = ", ".join(step["target_columns"])
            st.markdown(
                f"- {_md(source_label)}.{_md(source_cols)} → {_md(target_label)}.{_md(target_cols)}"
            )
            st.caption(
                f"traverse: {step['traverse']} · cardinality: {step['cardinality']} "
                f"(declared {step['declared_cardinality']}) · {step['join_type']} join · "
                f"relationship {step['relationship_id']}"
            )


# ---------------------------------------------------------------------------
# Data & uploads tab
# ---------------------------------------------------------------------------


def _render_data_tab(
    client: ApiClient, workspace_id: str, can_review: bool, can_write: bool
) -> None:
    try:
        datasets = _api(client, "GET", f"/workspaces/{workspace_id}/datasets")
    except ApiError as exc:
        st.error(exc.detail)
        return

    create_col, upload_col = st.columns(2)
    with create_col:
        st.subheader("New dataset")
        with st.form("create_dataset_form", clear_on_submit=True):
            name = st.text_input("Name", max_chars=120, placeholder="e.g. hr")
            description = st.text_input("Description (optional)", max_chars=2000)
            submitted = st.form_submit_button("Create dataset")
        if submitted:
            if not can_write:
                st.error("Viewers cannot create datasets.")
            else:
                payload = {"name": name, "description": description or None}
                try:
                    _api(
                        client,
                        "POST",
                        f"/workspaces/{workspace_id}/datasets",
                        json=payload,
                    )
                except ApiError as exc:
                    st.error(exc.detail)
                else:
                    _flash("success", f"Dataset {name!r} created.")
                    st.rerun()
        if not can_write:
            st.caption("Viewers cannot create datasets or upload versions.")

    with upload_col:
        st.subheader("Upload a version")
        if not datasets:
            st.caption("Create a dataset first.")
        else:
            dataset_labels = {
                dataset["id"]: (f"{dataset['name']} (v{dataset['version']}, {dataset['status']})")
                for dataset in datasets
            }
            dataset_id = st.selectbox(
                "Dataset",
                list(dataset_labels),
                format_func=dataset_labels.get,
                key="upload_dataset",
            )
            uploaded = st.file_uploader(
                "Workbook (.xlsx), CSV (.csv) or PDF (.pdf)",
                type=["xlsx", "csv", "pdf"],
                key="upload_file",
            )
            upload_clicked = st.button(
                "Upload version",
                type="primary",
                disabled=not can_write or uploaded is None,
                key="upload_button",
            )
            if upload_clicked and uploaded is not None:
                files = {
                    "file": (
                        uploaded.name,
                        uploaded.getvalue(),
                        uploaded.type or "application/octet-stream",
                    )
                }
                try:
                    version = _api(
                        client,
                        "POST",
                        f"/workspaces/{workspace_id}/datasets/{dataset_id}/versions",
                        files=files,
                    )
                except ApiError as exc:
                    st.error(exc.detail)
                else:
                    _flash(
                        "success",
                        f"Uploaded {uploaded.name} as v{version['version']} ({version['status']}).",
                    )
                    st.rerun()

    if not datasets:
        st.info("No datasets yet. Create one above, then upload a workbook, CSV or PDF.")
        return

    st.subheader("Datasets")
    st.dataframe(
        [
            {
                "Name": dataset["name"],
                "Description": dataset["description"] or "",
                "Latest version": dataset["version"],
                "Status": dataset["status"],
            }
            for dataset in datasets
        ],
        hide_index=True,
    )

    by_id = {dataset["id"]: dataset for dataset in datasets}
    detail_id = st.selectbox(
        "Inspect dataset",
        list(by_id),
        format_func=lambda did: by_id[did]["name"],
        key="inspect_dataset",
    )
    dataset = by_id[detail_id]
    if dataset["version"] < 1:
        st.info("This dataset has no versions yet.")
        return
    try:
        detail = _api(
            client,
            "GET",
            f"/workspaces/{workspace_id}/datasets/{detail_id}/versions/{dataset['version']}",
        )
    except ApiError as exc:
        st.error(exc.detail)
        return

    metrics = st.columns(5)
    metrics[0].metric("Version", f"v{detail['version']}")
    metrics[1].metric("Status", detail["status"])
    row_count = detail["row_count"] if detail["row_count"] is not None else "—"
    metrics[2].metric("Rows", row_count)
    metrics[3].metric("Tables", detail["table_count"])
    metrics[4].metric("Rejected rows", detail["rejected_row_count"])
    st.caption(
        f"{detail['source_type'].upper()} · {detail['source_filename']} · "
        f"{detail['size_bytes']:,} bytes · external processing allowed: "
        f"{detail['external_processing_allowed']}"
    )
    if detail.get("error"):
        st.error(detail["error"])
    if detail["status"] == "needs_review":
        st.warning("This version needs review before external processing is allowed.")
        if can_review and st.button(
            "Allow external processing for this version", key=f"allow_external_{detail['id']}"
        ):
            try:
                _api(
                    client,
                    "POST",
                    f"/workspaces/{workspace_id}/datasets/{detail_id}/versions/"
                    f"{detail['version']}/review",
                    json={"external_processing_allowed": True},
                )
            except ApiError as exc:
                st.error(exc.detail)
            else:
                _flash("info", "Version approved for external processing.")
                st.rerun()

    for table in detail["tables"]:
        label = (
            f"{table['name']} · {table['row_count']} rows · "
            f"{table['column_count']} columns · {table['kind']}"
        )
        with st.expander(label, expanded=len(detail["tables"]) == 1):
            for warning in table.get("warnings", []):
                st.warning(warning)
            rows = [
                {
                    "Column": column["name"],
                    "Type": column["inferred_type"],
                    "Nullable": column["nullable"],
                    "Role": column["role"],
                    "Sensitivity": column["sensitivity"],
                    "Reason": column["sensitivity_reason"] or "",
                    "Null rate": round(column["null_rate"], 4),
                    "Distinct": column["distinct_count"],
                    "Candidate key": column["is_candidate_key"],
                }
                for column in table["columns"]
            ]
            if rows:
                st.dataframe(rows, hide_index=True)
            else:
                st.caption("No columns were profiled for this table.")


# ---------------------------------------------------------------------------
# Retrieval, chat, agents, analytics and security tabs
# ---------------------------------------------------------------------------


def _render_rag_tab(client: ApiClient, workspace_id: str, datasets: list[dict[str, Any]]) -> None:
    st.subheader("Local RAG search")
    st.caption(
        "Searches indexed text locally and returns permission-checked citations. "
        "This is the deterministic retrieval layer; it does not call an LLM."
    )
    dataset_names = [dataset["name"] for dataset in datasets]
    with st.form("retrieval_search_form"):
        query = st.text_input(
            "Question or search query",
            placeholder="e.g. What does the incident report say about authentication?",
        )
        controls = st.columns([1.3, 1, 1])
        strategy = controls[0].selectbox(
            "Retrieval strategy",
            ["auto", "exact_field", "bm25", "tfidf", "semantic", "hybrid", "rerank"],
        )
        top_k = controls[1].number_input("Results", min_value=1, max_value=20, value=5)
        dataset = controls[2].selectbox("Dataset filter", ["All datasets", *dataset_names])
        submitted = st.form_submit_button("Search", type="primary")

    if submitted:
        if not query.strip():
            st.error("Enter a question or search query.")
            return
        payload: dict[str, Any] = {
            "query": query,
            "strategy": strategy,
            "top_k": int(top_k),
        }
        if dataset != "All datasets":
            payload["dataset"] = dataset
        try:
            st.session_state.rag_result = _api(
                client,
                "POST",
                f"/workspaces/{workspace_id}/retrieval/search",
                json=payload,
            )
        except ApiError as exc:
            st.error(exc.detail)
            return

    result = st.session_state.get("rag_result")
    if not result:
        st.info("Upload a document or workbook, then run a search to see citations.")
        return
    advisor = result["advisor"]
    metrics = st.columns(4)
    metrics[0].metric("Strategy", result["strategy"])
    metrics[1].metric("Citations", len(result["citations"]))
    metrics[2].metric("Indexed chunks", result["total_chunks"])
    metrics[3].metric("Collection", result["collection_version"])
    st.info(f"{advisor['intent']}: {advisor['reason']}")
    for citation in result["citations"]:
        title = (
            f"{citation['rank']}. {citation['dataset_name']} / "
            f"{citation['table_name']} · score {citation['score']:.3f}"
        )
        with st.expander(title):
            st.write(citation["excerpt"])
            st.caption(
                f"v{citation['source_version']} · {citation['column_name']} · "
                f"row {citation['row_number']} · {citation['coverage']}"
            )
            if st.button(
                "Open citation",
                key=f"open_citation_{citation['citation_id']}",
                icon=":material/open_in_new:",
            ):
                try:
                    opened = _api(
                        client,
                        "GET",
                        f"/workspaces/{workspace_id}/retrieval/citations/{citation['citation_id']}",
                    )
                except ApiError as exc:
                    st.error(exc.detail)
                else:
                    st.write(opened["excerpt"])
                    st.caption(f"Redacted: {opened['redacted']}")


def _render_chat_tab(client: ApiClient, workspace_id: str) -> None:
    st.subheader("Chat with your workspace")
    st.caption(
        "This local chat currently answers with deterministic retrieval excerpts and "
        "citations. A model-backed conversational answer is not connected yet."
    )
    if st.button("Clear chat", icon=":material/delete_sweep:", key="clear_chat"):
        st.session_state.chat_messages = []
        st.rerun()
    messages: list[dict[str, Any]] = st.session_state.setdefault("chat_messages", [])
    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message.get("citations"):
                with st.expander("Sources"):
                    for citation in message["citations"]:
                        st.caption(
                            f"{citation['dataset_name']} / {citation['table_name']} · "
                            f"{citation['excerpt']}"
                        )

    prompt = st.chat_input("Ask your workspace a question")
    if not prompt:
        return
    messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.status("Searching workspace", type="compact") as status:
            try:
                route = _api(
                    client,
                    "POST",
                    f"/workspaces/{workspace_id}/agents/route",
                    json={
                        "question": prompt,
                        "intent": "auto",
                        "sensitivity": "restricted",
                        "local_only": True,
                    },
                )
                search = _api(
                    client,
                    "POST",
                    f"/workspaces/{workspace_id}/retrieval/search",
                    json={"query": prompt, "strategy": "auto", "top_k": 5},
                )
            except ApiError as exc:
                status.update(label="Search failed", state="error")
                st.error(exc.detail)
                messages.append({"role": "assistant", "content": f"Error: {exc.detail}"})
                return
            status.update(label=f"Local retrieval · {route['provider']}", state="complete")
        citations = search["citations"]
        if citations:
            st.markdown(
                "I found these relevant workspace excerpts. A model is not connected, "
                "so this response is citation-first:"
            )
            for citation in citations:
                st.markdown(f"- {citation['excerpt']}")
            answer = "\n".join(f"- {citation['excerpt']}" for citation in citations)
        else:
            answer = "I could not find a matching excerpt in the indexed workspace text."
            st.info(answer)
        messages.append({"role": "assistant", "content": answer, "citations": citations})


def _render_agents_tab(client: ApiClient, workspace_id: str) -> None:
    st.subheader("Agent routing")
    st.caption(
        "Plan a safe route for an agent request. Provider adapters and model execution "
        "are not connected yet."
    )
    with st.form("agent_route_form"):
        question = st.text_area(
            "Agent task",
            placeholder="Summarize the latest incident reports and identify recurring causes.",
        )
        controls = st.columns(3)
        intent = controls[0].selectbox(
            "Intent", ["auto", "retrieval", "analytics", "summarization"]
        )
        sensitivity = controls[1].selectbox(
            "Data sensitivity", ["restricted", "sensitive", "internal", "public"]
        )
        mode = controls[2].selectbox("Routing mode", ["auto", "manual"])
        manual_provider = None
        if mode == "manual":
            manual_provider = st.selectbox(
                "Provider", ["deterministic", "ollama", "groq", "google"]
            )
        local_only = st.checkbox("Local-only execution", value=True)
        submitted = st.form_submit_button("Plan route", type="primary")

    if submitted:
        payload: dict[str, Any] = {
            "question": question,
            "intent": intent,
            "sensitivity": sensitivity,
            "mode": mode,
            "local_only": local_only,
        }
        if manual_provider:
            payload["provider"] = manual_provider
        try:
            st.session_state.agent_route = _api(
                client,
                "POST",
                f"/workspaces/{workspace_id}/agents/route",
                json=payload,
            )
        except ApiError as exc:
            st.error(exc.detail)
            return

    route = st.session_state.get("agent_route")
    if not route:
        st.info("Describe a task above to plan a policy-checked route.")
        return
    st.success(f"Route planned: {route['provider']} ({route['complexity']})")
    st.write(route["reason"])
    st.json(
        {
            "provider": route["provider"],
            "model": route["model"],
            "remote_allowed": route["remote_allowed"],
            "fallback_providers": route["fallback_providers"],
            "retry_budget": route["retry_budget"],
            "fallback_budget": route["fallback_budget"],
        }
    )


def _render_analytics_tab(client: ApiClient, workspace_id: str) -> None:
    st.subheader("Analytics")
    st.caption("Execute a strict, allowlisted JSON plan. No Python or arbitrary SQL is accepted.")
    example = {
        "engine": "pandas",
        "dataset": "your_dataset",
        "source": "your_table",
        "steps": [
            {
                "op": "group_by",
                "keys": ["department"],
                "metrics": [{"fn": "mean", "col": "salary", "as": "average_salary"}],
            },
            {"op": "sort", "by": ["average_salary"], "ascending": [False]},
            {"op": "limit", "rows": 20},
        ],
    }
    plan_text = st.text_area(
        "Analytics plan JSON",
        value=json.dumps(example, indent=2),
        height=280,
        help="Use the profiled dataset and table names shown in Data & uploads.",
    )
    execute_sql = st.checkbox("Also run read-only DuckDB parity check", value=True)
    if st.button("Execute plan", type="primary", key="execute_plan"):
        try:
            plan = json.loads(plan_text)
            endpoint = "execute-sql" if execute_sql else "execute"
            st.session_state.analytics_result = _api(
                client,
                "POST",
                f"/workspaces/{workspace_id}/analytics/{endpoint}",
                json=plan,
            )
        except json.JSONDecodeError as exc:
            st.error(f"Invalid JSON: {exc}")
            return
        except ApiError as exc:
            st.error(exc.detail)
            return

    result = st.session_state.get("analytics_result")
    if not result:
        return
    st.success(f"Executed with {result['engine']}: {result['row_count']} row(s)")
    if "parity" in result:
        st.write(f"SQL parity match: {result['parity']['matches']}")
    if result["rows"]:
        st.dataframe(result["rows"], hide_index=True)
    if result.get("sql"):
        with st.expander("Generated read-only SQL"):
            st.code(result["sql"], language="sql")


def _render_security_tab(client: ApiClient, workspace_id: str, can_review: bool) -> None:
    st.subheader("Security audit")
    if not can_review:
        st.warning("Only workspace owners and admins can view security audit events.")
        return
    try:
        events = _api(
            client,
            "GET",
            f"/workspaces/{workspace_id}/security/events",
            params={"limit": 100},
        )
    except ApiError as exc:
        st.error(exc.detail)
        return
    if not events:
        st.info("No security events recorded yet.")
        return
    st.dataframe(
        [
            {
                "Created": event["created_at"],
                "Event": event["event_type"],
                "Outcome": event["outcome"],
                "Metadata": json.dumps(event["metadata"], sort_keys=True),
            }
            for event in events
        ],
        hide_index=True,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(
        page_title="MindWeave",
        page_icon="◈",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    client = _client()
    _show_flash()
    if "tokens" not in st.session_state:
        _render_auth(client)
        return

    try:
        me = _api(client, "GET", "/auth/me")
        workspaces = _api(client, "GET", "/workspaces")
    except ApiError as exc:
        st.error(exc.detail)
        st.session_state.pop("tokens", None)
        return
    if not workspaces:
        st.info("No workspaces are available for this account.")
        return

    workspace_id, page, workspace = _render_navigation(me, workspaces, client)

    if st.session_state.get("_active_workspace") != workspace_id:
        st.session_state["_active_workspace"] = workspace_id
        for key in (
            "keys_table_selector",
            "upload_dataset",
            "inspect_dataset",
            "relationship_filter",
            "path_source",
            "path_target",
            "path_plan",
            "key_builder",
            "rag_result",
            "agent_route",
            "analytics_result",
            "chat_messages",
        ):
            st.session_state.pop(key, None)

    can_review = workspace["role"] in {"owner", "admin"}
    can_write = workspace["role"] in {"owner", "admin", "member"}

    if page == "Home":
        _render_home(client, workspace_id, workspace)
    elif page == "Chat":
        _page_header(
            "Chat", "Ask questions and keep a readable history of your workspace conversations."
        )
        _render_chat_tab(client, workspace_id)
    elif page == "Content Hub":
        _render_content_hub(client, workspace_id, can_review, can_write)
    elif page == "Knowledge":
        try:
            datasets = _api(client, "GET", f"/workspaces/{workspace_id}/datasets")
        except ApiError as exc:
            st.error(exc.detail)
        else:
            _render_knowledge(client, workspace_id, datasets)
    elif page == "Data sources":
        _render_data_sources(client, workspace_id, can_review, can_write)
    elif page == "Agents":
        _page_header(
            "Agents", "Plan safe routes for tasks using the workspace's policy boundaries."
        )
        _render_agents_tab(client, workspace_id)
    elif page == "Playground":
        _page_header(
            "Playground", "Run a validated analytics plan against approved workspace data."
        )
        _render_analytics_tab(client, workspace_id)
    elif page == "Runs":
        _render_runs(client, workspace_id, can_review)
    elif page == "Models & APIs":
        _render_setup_page(
            "Models & APIs",
            "Choose how MindWeave connects to model providers.",
            [
                ("Local inference", "Ollama configuration is not connected yet."),
                ("Cloud providers", "Groq and Google credentials are not connected yet."),
                (
                    "Current behavior",
                    "Routing, retrieval, redaction, and audit boundaries remain "
                    "local and deterministic.",
                ),
            ],
        )
    elif page == "Workflows":
        _render_setup_page(
            "Workflows",
            "Compose repeatable tasks from data, retrieval, and agent steps.",
            [
                ("Workflow builder", "Visual workflow execution is not implemented yet."),
                ("Scheduled runs", "Scheduling is not connected yet."),
                (
                    "Available today",
                    "Use Agents for route planning and Playground for validated analytics.",
                ),
            ],
        )
    else:
        _render_settings(workspace, client)


if __name__ == "__main__":
    main()
