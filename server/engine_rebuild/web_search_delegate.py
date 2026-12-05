"""web_search_delegate.py -- web search's project-level settings: the delegate, the
offer, the question and the saved "don't ask again" rule.

The global substitute control (settings dropdown) persists a delegate roster
AGENT id under config.json `web_search.delegate_agent_id`. This module resolves
that id to a usable delegate (model + credential + display name) and exposes the
pure offering predicate the route layer feeds into the web-search strip gate.

Honest-gate (ADR-026): a delegate is valid ONLY when the chosen agent's model is
web-capable per `model_supports_web_search` -- the SAME single-source gate the UI
toggle and the native-search offering already use. A deleted or incapable agent
resolves to None, and the tool answers one line naming where to set a source up.

webfinish (2026-11-14):
  * the OFFER (H3) -- every seat but a ``claude_code`` one is offered web_search,
    with or without a source (``should_offer_web_search``); a seat with none gets
    the tool's one line naming the setting, never a missing tool.
  * the QUESTION (H1) -- ``search_decision`` is the permission engine's answer for
    a web search: a card reading "Allow web search for: <query>?" unless this
    project saved "don't ask again". The live mode's posture (mode_policy) decides
    whether the card is shown or promoted (auto, bypass, heartbeat).
  * the SAVED RULE (H2) -- ``remember_tool_allow`` writes a per-project allow
    rule into ``<relay>/egress/search-rules.json`` (a protected folder, so the
    AI's own file tools cannot write it); ``tool_allowed`` reads it at every call.
    An unreadable file asks, never allows.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.model_router import Provider, detect_provider

# Delegate providers whose search path is IMPLEMENTED. Anthropic + the two
# Gemini routes (Google dev-API + Vertex) reuse sealed dispatched handlers;
# xAI + OpenAI use the one-shot Responses handler (responses_delegate_search,
# Slice B). detect_provider returns VERTEX for publishers/google/... ids, so
# VERTEX MUST be present for Vertex-pathed Gemini delegates.
_DELEGATE_PROVIDERS: frozenset[Provider] = frozenset(
    {Provider.ANTHROPIC, Provider.GOOGLE, Provider.VERTEX, Provider.XAI, Provider.OPENAI}
)


@dataclasses.dataclass(frozen=True)
class ResolvedDelegate:
    """A validated web-capable delegate agent."""
    agent_id: str
    model: str
    api_key: str
    display_name: str
    # argonglobal: the delegate's own Google Cloud project (paired with ITS
    # key) and whether it runs on Vertex whatever its model spelling.
    vertex_project: str = ""
    vertex_route: bool = False


def load_delegate_agent_id(relay_dir: str) -> str:
    """Read config.json `web_search.delegate_agent_id`; '' when unset/off.

    Mirrors stream_request_parser._load_yolo_mode's config read (utf-8-sig,
    defensive). Any read/parse failure yields '' (off) -- the substitute is
    opt-in, so the safe default is no delegate.
    """
    try:
        cfg_path = os.path.join(relay_dir or "./relay", "config.json")
        if not os.path.exists(cfg_path):
            return ""
        with open(cfg_path, "r", encoding="utf-8-sig") as fh:
            cfg: dict[str, Any] = json.load(fh)
        ws = cfg.get("web_search")
        if not isinstance(ws, dict):
            return ""
        val = ws.get("delegate_agent_id")
        return val.strip() if isinstance(val, str) else ""
    except Exception:
        return ""


def resolve_web_search_delegate(relay_dir: str, agent_manager: Any) -> ResolvedDelegate | None:
    """Resolve the configured delegate agent to a usable ResolvedDelegate.

    Returns None (no valid delegate) when: the setting is empty; the agent is
    not in the roster; the agent record has no model/api_key; the agent's model
    is NOT web-capable (honest-gate); or the agent's provider's delegate path is
    not implemented (all five web-capable providers -- Anthropic/Gemini/xAI/
    OpenAI -- are now wired; only DeepSeek stays out). Never raises.
    """
    agent_id = load_delegate_agent_id(relay_dir)
    if not agent_id:
        return None
    try:
        record = agent_manager.get_agent(agent_id)
    except Exception:
        record = None
    if not isinstance(record, dict):
        return None
    model = (record.get("model") or "").strip()
    api_key = (record.get("api_key") or "").strip()
    if not model or not api_key:
        return None
    if not model_supports_web_search(model, record):
        return None  # honest-gate: an incapable agent cannot be a delegate
    # Implemented-provider gate. detect_provider runs on the VERBATIM model id
    # (Vertex prefix intact -- NOT bared), so a Vertex Gemini resolves to VERTEX
    # and passes; xAI/OpenAI now resolve in (Slice B Responses delegate path).
    if not delegate_provider_supported(detect_provider(model)):
        return None
    display = (record.get("name") or record.get("display_name") or agent_id).strip()
    project, route = _delegate_vertex(record)
    # NOTE: model is threaded VERBATIM (no _bare_model_id) so the Gemini route
    # follows in the reused handler (LA ctx' Vertex note).
    return ResolvedDelegate(agent_id=agent_id, model=model, api_key=api_key,
                            display_name=display, vertex_project=project,
                            vertex_route=route)


def _delegate_vertex(record: dict) -> tuple[str, bool]:
    """The delegate record's own (project, vertex_route). A saved project that
    is not a project id is dropped, never sent (argonglobal)."""
    from server.engine_rebuild import vertex_url
    route = (record.get("provider") or "").strip().lower() == Provider.VERTEX.value
    try:
        project = vertex_url.clean_project(record.get("vertex_project"))
    except vertex_url.VertexRouteError:
        project = ""
    return project, route


def should_offer_web_search(agent_record: Any, can_call_tools: bool = True) -> bool:
    """Offering predicate (webfinish H3): every seat is offered web_search except a
    ``claude_code`` one, which searches with Claude Code's own tool -- two search
    tools on one seat would be a discrepancy, not a fallback.

    The source is NOT part of the offer: a seat with no native search and no
    delegate is still offered the tool, which then answers one line naming where
    to set one up (``tools/web_search._no_source_line``), so the AI always knows
    why it cannot search. *can_call_tools* False (a model that can neither search
    natively nor emit a tool call) offers nothing -- it could not call it. Keyed on
    the RAW record provider, like ``agent_capabilities.web_search_status``; a
    record that is not a mapping is an ordinary seat."""
    try:
        raw = str((agent_record or {}).get("provider") or "").strip().lower()
    except Exception:
        raw = ""
    return bool(can_call_tools) and raw != "claude_code"


def delegate_provider_supported(provider: Provider) -> bool:
    """True if *provider*'s delegate path is IMPLEMENTED.

    All five web-capable delegate providers are now wired: Anthropic + Google +
    Vertex reuse the sealed native dispatched handlers; xAI + OpenAI route to the
    one-shot Responses handler (responses_delegate_search, Slice B). This is the
    honest-gate that keeps the offering safe (no half-state: no offering a
    delegate the backend cannot execute). DeepSeek stays out -- it has no search
    API at all (it is the search consumer, never the delegate).
    """
    return provider in _DELEGATE_PROVIDERS


def delegate_ctx_fields(
    delegate: ResolvedDelegate | None, active_model_capable: bool
) -> tuple[str | None, str | None]:
    """The (model, api_key) to thread into the ToolContext for delegated search.

    Returns the delegate's (model, api_key) ONLY when the active model is
    web-INCAPABLE and a valid delegate is resolved -- the case
    WebSearchTool.execute consults on its no-native-handler branch. A capable
    active model returns (None, None): its native handler is found first, so the
    delegate fields are ignored. Pure; never raises.
    """
    if delegate is not None and not active_model_capable:
        return delegate.model, delegate.api_key
    return None, None


def delegate_vertex_fields(
    delegate: ResolvedDelegate | None, active_model_capable: bool
) -> tuple[str, bool]:
    """The delegate's (vertex_project, vertex_route) for the ToolContext, under
    the same rule as :func:`delegate_ctx_fields` -- set only when that pair is
    (argonglobal: the project travels with the delegate's key)."""
    if delegate is not None and not active_model_capable:
        return delegate.vertex_project, delegate.vertex_route
    return "", False


# -- the question and the saved rule (webfinish H1 + H2) ------------------------

_log = logging.getLogger(__name__)
_RULES_NAME = "search-rules.json"
_CARD_QUERY_CAP = 200
# One lock for the rules file's read -> mutate -> write, across every caller.
_rules_lock = threading.Lock()
_SAVE_FAILED = ("HyperRelay could not save \"don't ask again\" for web search, so it "
                "will ask again next time")


class RulesUnreadable(Exception):
    """The rules file exists but cannot be read as rules: callers ask, never allow."""


def _rules_path() -> Path | None:
    try:
        from server.routes.shared_state import state
        relay = getattr(state, "relay_dir", "") or ""
    except Exception:
        relay = ""
    return Path(relay) / "egress" / _RULES_NAME if relay else None


def _project_key(project_root: str) -> str:
    """One spelling per project folder: resolved, case-folded where the OS is."""
    try:
        return os.path.normcase(str(Path(project_root or ".").resolve()))
    except Exception:
        return os.path.normcase(os.path.abspath(project_root or "."))


def _read_rules(path: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as exc:
        raise RulesUnreadable(str(exc)) from exc
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict) or not all(
            isinstance(v, list) for v in projects.values()):
        raise RulesUnreadable("not a rules file")
    return projects


def _write_rules(path: Path, projects: dict) -> None:
    from server.engine_rebuild.confinement.protected_integrity import write_json_trusted

    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_trusted(path, {"projects": projects}, atomic=True, newline=True,
                       tmp=path.with_name(path.name + ".tmp"), indent=2,
                       ensure_ascii=False, sort_keys=True)


def tool_allowed(tool_name: str, project_root: str) -> bool:
    """True only when this project saved "don't ask again" for *tool_name*. Read
    from disk at every call (a removed rule asks at the next call); a missing,
    unbooted or unreadable file is False -- the card shows."""
    path = _rules_path()
    if path is None:
        return False
    try:
        with _rules_lock:
            projects = _read_rules(path)
    except RulesUnreadable:
        _log.warning("web search rules file unreadable -- asking (fail-closed)")
        return False
    return tool_name in projects.get(_project_key(project_root), [])


def remember_tool_allow(tool_name: str, project_root: str) -> str | None:
    """Save "don't ask again" for *tool_name* in this project. The saved value is
    read first and the file is written only when the rule is new (saved twice =
    one rule). Returns None on success, else the plain-words reason it was not
    saved (the call the person approved still runs, once). Never raises."""
    path = _rules_path()
    if path is None:
        return _SAVE_FAILED + " (no settings folder is open)."
    key = _project_key(project_root)
    try:
        with _rules_lock:
            projects = _read_rules(path)
            if tool_name in projects.get(key, []):
                return None
            projects.setdefault(key, []).append(tool_name)
            _write_rules(path, projects)
    except RulesUnreadable:
        # fix2 G2: the path and the way out are for the person (the log); the note
        # the AI reads names no protected file and no way to change it.
        _log.warning("web search rules file %s could not be read and was left as it is; "
                     "to use \"don't ask again\" again, delete that file -- it holds only "
                     "web search rules", path)
        return _SAVE_FAILED + " (the saved web-search choices could not be read; asking instead)."
    except Exception:
        _log.warning("web search rule save failed", exc_info=True)
        return _SAVE_FAILED + " (the rules file could not be written)."
    return None


def forget_tool_allow(tool_name: str, project_root: str) -> bool:
    """Remove this project's saved rule for *tool_name*; True when one was removed."""
    path = _rules_path()
    if path is None:
        return False
    key = _project_key(project_root)
    try:
        with _rules_lock:
            projects = _read_rules(path)
            if tool_name not in projects.get(key, []):
                return False
            projects[key] = [t for t in projects[key] if t != tool_name]
            if not projects[key]:
                del projects[key]
            _write_rules(path, projects)
    except Exception:
        _log.warning("web search rule removal failed", exc_info=True)
        return False
    return True


def card_query(query: Any) -> str:
    """The query as the card shows it: whitespace and newlines collapsed to one
    space, invisible and direction-changing characters dropped, at most 200
    characters (cut with "...")."""
    if not isinstance(query, str):
        return ""
    kept = "".join(c for c in query if c.isprintable() or c.isspace())
    shown = " ".join(kept.split())
    return shown if len(shown) <= _CARD_QUERY_CAP else shown[:_CARD_QUERY_CAP] + "..."


def search_decision(tool_name: str, params: dict, project_root: str,
                    session_id: str | None = None):
    """The permission engine's answer for a web search (H1 + H2): SAFE_AUTO where
    the live mode runs a search unasked (auto, bypass, heartbeat -- decided HERE,
    before the promotion band, so the safety reviewer never sees it, as on master:
    fix2 G1), or when this project saved "don't ask again"; otherwise the card."""
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    if search_runs_unasked(session_id):
        return PermissionDecision(
            tier=PermissionTier.SAFE_AUTO, reason="web search runs unasked in this mode")
    if tool_allowed(tool_name, project_root):
        return PermissionDecision(
            tier=PermissionTier.SAFE_AUTO,
            reason="web search is saved as \"don't ask again\" for this project")
    shown = card_query((params or {}).get("query") if isinstance(params, dict) else None)
    return PermissionDecision(
        tier=PermissionTier.ASK_USER,
        reason=f"Allow web search for: {shown}?" if shown else "Allow web search?",
        card_kind="web_search")


def search_runs_unasked(session_id: str | None) -> bool:
    """webfinish H5: True when the live mode runs a web search without asking
    (auto, bypass, heartbeat), read per request so a mode change mid-reply holds
    from the next model call. An unknown or unset mode asks: False, so an
    in-stream search (OpenAI, xAI) is not sent and the carded tool is used."""
    try:
        from server.engine_rebuild import mode_state
        from server.engine_rebuild.mode_policy import Tier, approval_posture

        return approval_posture(mode_state.get_mode(session_id or ""), Tier.NET_SEARCH) == "auto"
    except Exception:
        return False


def remember_on_accept(card_kind: Any, scope: Any, tool_name: str,
                       project_root: str) -> str | None:
    """webfinish H2, the accept path: a web-search card accepted with the
    ``project`` scope saves "don't ask again" BEFORE the search runs. Returns the
    plain-words note when it could not be saved (the approved search still runs
    once); any other card or scope saves nothing and returns None."""
    if card_kind != "web_search" or scope != "project":
        return None
    return remember_tool_allow(tool_name, project_root)


def with_unsaved_note(result_block: Any, note: str | None) -> Any:
    """*result_block* with *note* added, so the AI and the person see that "don't
    ask again" was not saved; unchanged with no note or non-text content. A JSON
    object result (the search results card parses it) gets the note in its ``note``
    field, after any note already there (fix1 F2); other text gets a plain line."""
    content = getattr(result_block, "content", None)
    if not note or not isinstance(content, str):
        return result_block
    try:
        body = json.loads(content)
    except ValueError:
        body = None
    if isinstance(body, dict):
        old = body.get("note")
        body["note"] = f"{old} {note}" if isinstance(old, str) and old else note
        return dataclasses.replace(result_block, content=json.dumps(body))
    return dataclasses.replace(result_block, content=f"{content}\n\n({note})")
