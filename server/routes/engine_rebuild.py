"""
Engine Rebuild Route -- prompt compilation & live streaming surface

Handles: /api/engine-rebuild/chat

Two modes:
  - **Compile mode** (``"stream": false`` or absent): returns the compiled
    prompt payload as JSON.  Sprint 1 behavior, preserved for tests and
    debugging.
  - **Stream mode** (``"stream": true``): compiles the prompt, runs the
    agent loop against the live LLM, and streams SSE events back to the
    caller.  Sprint 2 Slice K addition.  Stream-specific logic lives in
    ``engine_rebuild_stream.py`` to stay under the anti-monolith ceiling.
"""

import logging
import os

from server.engine_rebuild import compile_prompt
from server.engine_rebuild.assembler import PromptCompilationConfig
from server.engine_rebuild.customization_bootstrap import (
    ensure_customization_bootstrap,
)
from server.engine_rebuild.mode_policy import normalize_interaction_mode
from server.engine_rebuild.presentation import resolve_output_style
from server.engine_rebuild import approval_broker, question_broker, turn_cancel, mode_state
from server.routes import engine_rebuild_auto_blocked
from server.routes.engine_rebuild_stream import handle_stream
from server.routes.handler_utils import (
    read_json_body,
    send_json_response,
)
from server.routes.shared_state import state
from server.routes.stream_request_parser import _resolve_session_id

_log = logging.getLogger(__name__)


def _run_bootstrap(data: dict) -> None:
    """Fire the one-time scaffold+migrate pass for the resolved project root.

    Bootstrap failure is swallowed -- a chat request must never 500 because
    a receipt file could not be written. The report is still logged.
    """
    _get_root = getattr(state, "get_active_project_root", None)
    resolved = _get_root() if callable(_get_root) else (
        getattr(state, "active_project_root", None) or os.getcwd()
    )
    project_root = data.get("project_root", resolved)
    if not project_root:
        return
    try:
        report = ensure_customization_bootstrap(project_root)
    except Exception as exc:  # noqa: BLE001 -- defensive; bootstrap must not block chat
        _log.warning("bootstrap unexpected failure for %s: %s", project_root, exc)
        return
    if report.project_action != "already" or report.user_action != "already":
        _log.info(
            "customization bootstrap: project=%s user=%s surfaces=%s warnings=%d",
            report.project_action, report.user_action,
            report.project_surfaces_migrated + report.user_surfaces_migrated,
            len(report.warnings),
        )
    else:
        _log.debug("customization bootstrap: no-op (both tiers already migrated)")


# ===================================================================
# GET handlers
# ===================================================================

def handle_get(handler, path, query):
    """Handle GET requests for rebuild engine endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/engine-rebuild/a3-config':
        return _get_a3_config(handler)
    if path == '/api/engine-rebuild/security-proposals':
        return _get_security_proposals(handler)
    if path == '/api/engine-rebuild/security-settings':
        return _get_security_settings(handler)
    if path == '/api/engine-rebuild/grants':
        return _get_grants(handler, query)
    if path == '/api/engine-rebuild/audit':
        return _get_audit(handler, query)
    if path == '/api/engine-rebuild/tool-timeouts':
        return _get_tool_timeouts(handler)
    return engine_rebuild_auto_blocked.handle_get(handler, path, query)


# ===================================================================
# POST handlers
# ===================================================================

def handle_post(handler, path):
    """Handle POST requests for rebuild engine endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/engine-rebuild/chat':
        return _post_rebuild_chat(handler)
    if path == '/api/engine-rebuild/answer-question':
        return _post_answer_question(handler)
    if path == '/api/engine-rebuild/approve':
        return _post_approve(handler)
    if path == '/api/engine-rebuild/stop':
        return _post_stop(handler)
    if path == '/api/engine-rebuild/set-mode':
        return _post_set_mode(handler)
    if path == '/api/engine-rebuild/a3-config':
        return _post_a3_config(handler)
    if path == '/api/engine-rebuild/security-interaction':
        return _post_security_interaction(handler)
    if path == '/api/engine-rebuild/security-proposals/resolve':
        return _post_security_proposal_resolve(handler)
    if path == '/api/engine-rebuild/security-settings':
        return _post_security_settings(handler)
    if path == '/api/engine-rebuild/grants/revoke':
        return _post_grants_revoke(handler)
    if path == '/api/engine-rebuild/tool-timeouts':
        return _post_tool_timeouts(handler)
    return engine_rebuild_auto_blocked.handle_post(handler, path)


# ===================================================================
# /api/engine-rebuild/chat -- mode router
# ===================================================================

def _post_rebuild_chat(handler):
    """POST /api/engine-rebuild/chat -- Rebuild engine entry point.

    Routes to stream mode or compile mode based on the ``stream`` field.
    """
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400

    # -- oneengine-a: this is the only engine. A stale engine_mode stamp ('stable',
    # 'v1', garbage) from an old page is not a reason to refuse or redirect the
    # send -- it runs here like any other (server/routes/one_engine.py).

    # -- Auto-bootstrap .pinpals/ on first request in a new project context.
    _run_bootstrap(data)

    if data.get("stream"):
        _img_att = data.get("image_attachments", [])
        print(f"[RouteEntry] POST /api/engine-rebuild/chat -- image_attachments: {len(_img_att) if isinstance(_img_att, list) else 'NOT A LIST'} items")
        return handle_stream(handler, data)

    # -- Compile-only mode (Sprint 1 behavior)
    status_code, body = compile_and_serialize(data)
    send_json_response(handler, body, status=status_code)
    return True


# ===================================================================
# Compile mode -- JSON response (Sprint 1 behavior, preserved)
# ===================================================================

def compile_and_serialize(data: dict) -> tuple[int, dict]:
    """Parse *data*, run prompt compilation, return (status, response_body).

    Extracted so that unit tests can call this directly without an HTTP
    handler object.
    """
    # -- Required fields
    provider = data.get('provider')
    model = data.get('model')
    if not provider:
        return 400, {"error": "missing_field", "field": "provider"}
    if not model:
        return 400, {"error": "missing_field", "field": "model"}

    # -- Optional fields with defaults
    agent_name = data.get('agent_name', 'default')
    agent_id = data.get('agent_id', '')
    enabled_tools = tuple(data.get('enabled_tools', []))
    session_context = data.get('session_context', {})
    language_preference = data.get('language_preference')

    # -- Resolve output style if requested
    style_name = data.get('output_style_name')
    output_style = resolve_output_style(style_name) if style_name else None

    # CAPA-1: thread the interaction mode into the compile-only/preview path too,
    # normalized via the SAME mode_policy vocabulary the streaming parser uses --
    # a preview that compiles a different persona than streaming would is a
    # diagnostic that lies.  web_search_capable stays False here: this endpoint
    # has no agent_record to resolve the capability from, so it renders the plain
    # conversational persona for web_chat (an honest default, never a fake
    # search promise; §14).
    interaction_mode = normalize_interaction_mode(data.get('interaction_mode'))

    # -- Build config
    config = PromptCompilationConfig(
        agent_name=agent_name,
        agent_id=agent_id,
        provider=provider,
        model=model,
        project_root=data.get('project_root', os.getcwd()),
        relay_dir=data.get('relay_dir', ''),
        enabled_tools=enabled_tools,
        session_context=session_context,
        output_style=output_style,
        language_preference=language_preference,
        interaction_mode=interaction_mode,
    )

    # -- Compile
    try:
        payload = compile_prompt(config)
    except Exception as exc:
        return 500, {"error": "prompt_compilation_failed", "detail": str(exc)}

    # -- Serialize response
    return 200, {
        "engine": "rebuild",
        "status": "ok",
        "segment_count": len(payload.segments),
        # Segment indices carrying a cache breakpoint; each closes the prefix
        # segments[0..i] INCLUSIVE. Empty when no prefix cleared the model's
        # minimum cacheable size. Replaces the retired single `boundary_index`.
        "cache_breakpoints": list(payload.cache_breakpoints),
        "diagnostics": {
            "provider": payload.diagnostics.provider,
            "model": payload.diagnostics.model,
            "total_token_estimate": payload.diagnostics.total_token_estimate,
            "content_hash": payload.diagnostics.content_hash,
            "context_budget": payload.diagnostics.context_budget,
            "section_count": len(payload.diagnostics.section_fingerprints),
        },
        "segments": payload.segments,
    }


# ===================================================================
# /api/engine-rebuild/answer-question -- user answers a pending question
# ===================================================================

def _post_answer_question(handler):
    """POST /api/engine-rebuild/answer-question

    Resolves a pending AskUserQuestion pause.  Expects JSON body:
        { "session_id": "...", "answers": { "question text": "selected answer", ... } }
    """
    data = read_json_body(handler)
    if data is None:
        return True

    session_id = data.get("session_id")
    if not session_id:
        send_json_response(
            handler,
            {"error": "missing_field", "field": "session_id"},
            status=400,
        )
        return True

    answers = data.get("answers", {})
    resolved = question_broker.resolve_answer(session_id, {"answers": answers})

    if resolved:
        send_json_response(handler, {"success": True})
    else:
        send_json_response(
            handler,
            {"error": "no_pending_question", "session_id": session_id},
            status=404,
        )
    return True


# ===================================================================
# /api/engine-rebuild/approve -- user resolves a pending tool approval
# ===================================================================

def _post_approve(handler):
    """POST /api/engine-rebuild/approve  (Epic A / A2a)

    Resolves a pending interactive tool-approval pause from a separate
    request, mirroring _post_answer_question. Expects JSON body:
        { "session_id": "...", "action": "accept"|"deny"|"steer"|"cancel",
          "steer_text": "..."   # optional; only meaningful for action="steer"
        }

    Returns ``{ "resolved": bool }`` -- True when a pending approval for the
    session was found and resolved, False when none was pending (e.g. the
    pause already cleaned up on disconnect, or a duplicate resolve).
    """
    data = read_json_body(handler)
    if data is None:
        return True

    session_id = data.get("session_id")
    if not session_id:
        send_json_response(
            handler,
            {"error": "missing_field", "field": "session_id"},
            status=400,
        )
        return True

    decision = _build_approve_decision(data)
    resolved = approval_broker.resolve_decision(session_id, decision)
    send_json_response(handler, {"resolved": resolved})
    return True


# _VALID_GRANT_SCOPES and _apply_grant_revoke live in engine_rebuild_grant_revoke
# (sec-9: this file is over the size ceiling); re-exported for every caller.
from server.routes.engine_rebuild_grant_revoke import (  # noqa: E402  (re-exports)
    _VALID_GRANT_SCOPES,
    _apply_grant_revoke,
)


def _build_approve_decision(data: dict) -> dict:
    """Build the approval decision dict from the POST body. Pure (no HTTP handler)
    so tests exercise the validation directly -- mirrors _apply_set_mode.

    Copies `steer_text` (unchanged) and `grant_scope` (T1-e1 T2) with the SAME
    optional-field pattern, but grant_scope is VALIDATED: a value outside
    {once,session,project} is dropped with a loud log line rather than passed to
    the accept branch (a typo'd scope must not silently vanish INTO a grant, and
    must never be reinterpreted as a deny)."""
    action = (data or {}).get("action", "deny")
    decision = {"action": action}
    steer_text = (data or {}).get("steer_text")
    if steer_text is not None:
        decision["steer_text"] = steer_text
    grant_scope = (data or {}).get("grant_scope")
    if grant_scope is not None:
        # isinstance guard FIRST (F2 fix): `x in frozenset` raises TypeError for
        # any unhashable x (list/dict) -- a typo'd string must be dropped, not a
        # malformed payload crash the route with a 500.
        if isinstance(grant_scope, str) and grant_scope in _VALID_GRANT_SCOPES:
            decision["grant_scope"] = grant_scope
        else:
            _log.warning(
                "engine-rebuild approve: dropping invalid grant_scope %r "
                "(must be one of once|session|project); approval proceeds without a grant",
                grant_scope,
            )
    return decision


# ===================================================================
# /api/engine-rebuild/stop -- explicit Stop signal (interrupt-path-fix)
# ===================================================================

def _post_stop(handler):
    """POST /api/engine-rebuild/stop  (Epic A / interrupt-path-fix; stopall-a)

    Stop cancels the turn it names -- the send's ``action_id`` -- or every
    live turn of the chat (``turn_cancel.stop``): the pump, every wait point,
    the open approval (cancel, the tool not run) and question (stopped).
    Keyed on the stream pump's session id (``_resolve_session_id``) and the
    chat file. No stream id is needed: the phone or a reload stops it too.
    A Stop before the stream began is kept for the hold's send (``pending``).

    Body: { "session_id" | "chat" (+ agent_id), "action_id"? } -- all text.
    Returns { "stopped": true, "turns": [<the turn ids it cancelled>] }; an
    empty list means nothing was running. A body naming no chat: 400.
    """
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400
    bad = turn_cancel.stop_body_error(data)
    if bad is not None:
        send_json_response(handler, bad, status=400)
        return True
    send_json_response(handler, turn_cancel.stop(_resolve_session_id(data), data.get("chat") or "",
                                                 data.get("action_id") or ""))
    return True


# ===================================================================
# /api/engine-rebuild/set-mode -- live interaction-mode change (C2 Slice D)
# ===================================================================

# C2 F3: two SEPARATE concepts that happen to share the literal "bypass" today.
# Splitting them (CQ 2026-07-15) so a future rename of either the mode name OR the
# confirm word cannot silently break the consent gate by drift.
#   _BYPASS_MODE_NAME   -- the interaction_mode value that triggers the consent gate.
#   _BYPASS_CONSENT_WORD -- the typed confirm word the POST must echo in `consent`
#     (mirrors the frontend BYPASS_CONFIRM_WORD in js/components/bypass-consent-copy.js
#     + the literal the modal enables Enable on).
_BYPASS_MODE_NAME = "bypass"
_BYPASS_CONSENT_WORD = "bypass"


def _apply_set_mode(data: dict) -> tuple[int, dict]:
    """Validate + apply a live interaction-mode change. Pure (no HTTP handler) so
    tests exercise it directly -- mirrors compile_and_serialize.

    Returns (status, body). For a normal mode: (200, {"mode": <canonical>}). For
    BYPASS (true yolo): the body MUST carry an explicit `consent` field equal to the
    typed confirm word ('bypass'); absent/mismatch -> (400, {"error": ...}) and the
    mode is NOT changed.

    HONEST FRAMING (binding for docs + review, spec sec.6): this consent field is
    API-contract EXPLICITNESS on a single-user LOCAL app -- NOT a security wall
    against the user's own curl (the user can always type/send the word). It mirrors
    the per-entry consent modal the UI shows on every bypass entry, and is disclosed
    exactly like the egress speed-bump + the repl OS-FS residual: an honest,
    deliberate friction, never presented as a boundary it is not.
    """
    requested = (data or {}).get("interaction_mode")
    if requested == _BYPASS_MODE_NAME:
        if (data or {}).get("consent") != _BYPASS_CONSENT_WORD:
            return 400, {
                "error": "bypass_consent_required",
                "field": "consent",
                "hint": (
                    "interaction_mode 'bypass' requires an explicit consent field "
                    f"equal to '{_BYPASS_CONSENT_WORD}' (the typed confirm word)."
                ),
            }
    session_id = _resolve_session_id(data)
    _prev_mode = mode_state.get_mode(session_id)
    canonical = mode_state.set_mode(session_id, requested)
    body = {"mode": canonical}
    # Confinement T0 (spec §6.6): leaving a high-autonomy mode surfaces the digest.
    _HIGH = ("auto", "bypass")
    if _prev_mode in _HIGH and canonical not in _HIGH:
        try:
            from server.engine_rebuild.tool_dispatcher import _get_audit_log
            body["exit_digest"] = _get_audit_log().digest(session_id, modes=_HIGH)
            body["exit_digest"]["exited_mode"] = _prev_mode
        except Exception:
            pass  # digest is best-effort; the mode change itself must not fail
    return 200, body


def _post_set_mode(handler):
    """POST /api/engine-rebuild/set-mode  (C2 Slice D -- live mode change)

    Updates the session's CURRENT interaction mode in mode_state, keyed on the SAME
    session_id the stream pump uses (via _resolve_session_id). The next tool decision in the
    loop reads it (AXIS-2).

    Body: { "session_id": "...", "interaction_mode": "...", ["consent": "bypass"] } -- or the
    chat + agent_id fields the stream send carried (collapsed by _resolve_session_id).
    BYPASS additionally requires the `consent` field (C2 F3, _apply_set_mode).
    Returns { "mode": "<canonical>" } on 200, or a named error on 400.
    """
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400
    status, body = _apply_set_mode(data)
    send_json_response(handler, body, status=status)
    return True


# ===================================================================
# /api/engine-rebuild/a3-config -- A3 overseer settings (ADR-057)
#
# EXTRACTED to server/routes/engine_rebuild_security.py (e2-s1, sec-9 extraction
# mandate -- this file was already past the soft ceiling before e2-s1 touched it,
# and the slice adds the per-review-class denylist plus the staged-write layer).
# Re-exported here so the dispatch tables above and every existing caller keep
# addressing the same names: the move is a relocation, not an interface change.
# ===================================================================

from server.routes.engine_rebuild_security import (  # noqa: E402  (re-exports)
    _a3_config_body,
    _apply_a3_config,
    _get_a3_config,
    _get_security_proposals,
    _post_a3_config,
    _post_security_interaction,
    _post_security_proposal_resolve,
)

# ===================================================================
# /api/engine-rebuild/security-settings -- the e2-s3 posture store
#
# Its own module for the same sec-9 reason as the block above, and because the
# posture store is a different owner's state from A3's (design sec-5 R-5, one file
# per owner). Re-exported here so the dispatch tables address one flat namespace.
# ===================================================================

from server.routes.engine_rebuild_security_settings import (  # noqa: E402  (re-exports)
    _get_security_settings,
    _post_security_settings,
)


# ===================================================================
# /api/engine-rebuild/tool-timeouts -- the user's ceilings
#
# This route is the ONLY write path to tool_timeouts.json. That is the primary,
# structural half of the protected-config discipline: the agent-facing config
# tool addresses exactly one file (relay/config.json) and cannot reach this one.
# ===================================================================

def _apply_tool_timeout_change(data: dict, relay_dir: str) -> tuple[int, dict]:
    """Pure-ish merge of ONE row's change into the stored overrides.

    Three mutually exclusive intents, each its own explicit field rather than a
    value the caller has to encode into `seconds`:
      * {"key": k, "seconds": n}   -- set a numeric ceiling
      * {"key": k, "no_limit": true} -- remove the ceiling entirely
      * {"key": k, "reset": true}  -- go back to tracking the shipped default

    "No limit" is a separate FIELD, not a magic value of `seconds`, so a client
    cannot arrive at unbounded by accident: there is no number that means it, and
    a fat-fingered 0 or -1 is rejected as garbage rather than read as forever.
    """
    from server.engine_rebuild.timeout_config import (
        NO_LIMIT, effective_timeouts, entry_for, load_timeout_overrides,
        save_timeout_overrides,
    )

    key = str(data.get("key", "") or "").strip()
    if entry_for(key) is None:
        return 400, {"error": "unknown_timeout_key", "key": key}

    overrides = load_timeout_overrides(relay_dir)

    if data.get("reset"):
        overrides.pop(key, None)
    elif data.get("no_limit"):
        overrides[key] = NO_LIMIT
    else:
        raw = data.get("seconds")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
            return 400, {"error": "seconds_must_be_a_positive_number", "key": key}
        overrides[key] = raw

    save_timeout_overrides(relay_dir, overrides)
    return 200, {"timeouts": effective_timeouts(relay_dir)}


def _get_tool_timeouts(handler):
    """GET /api/engine-rebuild/tool-timeouts -- every ceiling with its current
    effective value, whether that value is ours or the user's, and the shipped
    default to reset back to."""
    from server.engine_rebuild.timeout_config import effective_timeouts
    send_json_response(handler, {"timeouts": effective_timeouts(state.relay_dir or "")})
    return True


def _post_tool_timeouts(handler):
    """POST /api/engine-rebuild/tool-timeouts -- set, remove, or reset one row."""
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400
    status, body = _apply_tool_timeout_change(data, state.relay_dir or "")
    send_json_response(handler, body, status=status)
    return True


# ===================================================================
# /api/engine-rebuild/grants -- active-grants indicator surface (T1-e1 T5)
# ===================================================================

def _grants_list_body(session_id: str) -> dict:
    """Merge BOTH grant stores into ONE user-facing surface (rider 1): reach path
    grants (grant_store) + egress host grants (egress policy), each tagged with
    its `kind` and `scope`. The fork is an implementation detail the user never
    sees. Read fresh from the canonical stores -- no third cache (ADR-026). Each
    store read is independently fail-safe so one unreadable store never blanks
    the whole panel."""
    out: list[dict] = []
    try:
        from server.engine_rebuild.confinement.grant_singleton import get_grant_store
        for g in get_grant_store().live_grants(session_id):
            out.append({
                "kind": "reach",
                "scope": g.get("scope"),
                "target": g.get("path"),
                "granted_at": g.get("granted_at"),
                # T1-e1-R2 provenance: why the grant exists (user_pointed vs
                # scope_button) so the panel can label it; default conservatively.
                "origin": g.get("origin", "scope_button"),
            })
    except Exception:
        _log.warning("grants list: reach store read failed", exc_info=True)
    try:
        from server.engine_rebuild.confinement.egress import host_grant_policy
        for h in host_grant_policy().live_hosts(session_id):
            out.append({
                "kind": "egress",
                "scope": h.get("scope"),
                "target": h.get("host"),
                # Egress host grants only ever come from a scope-button accept
                # (there is no pointed-host mechanism) -- always scope_button.
                "origin": "scope_button",
            })
    except Exception:
        _log.warning("grants list: egress store read failed", exc_info=True)
    return {"grants": out}


def _audit_list_body(session_id: str, limit: int = 200) -> dict:
    """Session-scoped confinement DECISION history (the audit panel's only data
    source). A view over the canonical on-disk stream (ADR-026) -- no cache, no
    interpretation: entries were token-shape-scrubbed at WRITE time, so this
    adds no new sanitization responsibility. Fail-safe: an unbound audit log
    (relay dir not yet bound) or an unreadable file yields an empty list, never
    an error -- the panel must never block the UI."""
    try:
        from server.engine_rebuild.tool_dispatcher import _get_audit_log
        log = _get_audit_log()
        if log is None:
            return {"entries": []}
        return {"entries": log.entries(session_id, limit=limit)}
    except Exception:
        _log.warning("audit list: read failed", exc_info=True)
        return {"entries": []}


def _q1(query, key: str) -> str:
    """First value of a query param as a string, or "" -- TOTAL.

    parse_qs always hands back {str: [str]}, but this route is a read-only
    history surface reached straight from a URL bar, and the one thing it must
    never do is 500: a panel that errors is indistinguishable, to the user, from
    a session that decided nothing. Every shape that is not the expected one
    resolves to "" rather than raising.
    """
    if not isinstance(query, dict):
        return ""
    vals = query.get(key)
    if isinstance(vals, (list, tuple)):
        return str(vals[0]) if vals and vals[0] is not None else ""
    return str(vals) if isinstance(vals, str) else ""


def _get_audit(handler, query) -> bool:
    """GET /api/engine-rebuild/audit?session_id=...  |  ?chat=...[&agent_id=...]

    Input-validation-and-output only (sec.9): the id resolution is the route's
    EXISTING shared helper, not a second one.

    WHY THE CHAT FALLBACK EXISTS (D4). The Rebuild client learns a session id at
    exactly two points -- a RESUMED turn's own `options.session_id`, and the
    `approval_request` frame -- and the transport emits no session-start event.
    So a FRESH turn that never shows an approval card (bypass/auto mode, where
    tools run uncarded) leaves the frontend with no id at all, and the history
    read scoped to "" while the server held every decision. That is the ORIGINAL
    motivating case the 7e687ea3 client fix could not reach.

    The id cannot be computed client-side: it is a server-minted `chat_uuid`
    looked up through edit_log, and a JS copy of the read/write transform is the
    exact drift `server/engine_rebuild/session_ids.py` exists to prevent. So the
    CLIENT sends what it has known since the turn was posted -- `chat` (+ the
    optional `agent_id`) -- and the SERVER resolves it through the same
    `_resolve_session_id` the write path, /stop and /set-mode all key on. Same
    function, same keyspace; mirrors the /set-mode identity fallback that
    js/services/interaction-mode.js already feeds.

    PRECEDENCE IS UNCHANGED: an explicit session_id still wins. It is passed
    straight through, and `_resolve_session_id` returns it (sanitized) without
    consulting `chat` at all -- so the fallback can only ever fill a hole, never
    override a caller who named the session.

    Absent/empty BOTH params keeps the pre-existing behavior exactly: the empty
    scoped read, whose body is the empty entries list.
    """
    session_id = _q1(query, "session_id")
    if not session_id:
        chat = _q1(query, "chat")
        if chat:
            # The same dict shape the chat POST carries, so ONE resolver serves
            # the read and the write side. agent_id is forwarded only when the
            # caller supplied it -- _resolve_session_id owns the "default"
            # fallback, and duplicating that default here would be a second
            # place for it to drift.
            data = {"chat": chat}
            agent_id = _q1(query, "agent_id")
            if agent_id:
                data["agent_id"] = agent_id
            session_id = _resolve_session_id(data)
    try:
        limit = min(int(_q1(query, "limit") or "200"), 500)
    except (TypeError, ValueError):
        limit = 200
    send_json_response(handler, _audit_list_body(session_id, limit))
    return True


def _get_grants(handler, query):
    """GET /api/engine-rebuild/grants?session_id=... -- live grant listing for
    the active-grants indicator. Input-validation-and-output only (sec.9); all
    logic delegates to the canonical stores via _grants_list_body."""
    session_id = (query.get("session_id") or [""])[0] if isinstance(query, dict) else ""
    send_json_response(handler, _grants_list_body(session_id))
    return True


def _post_grants_revoke(handler):
    """POST /api/engine-rebuild/grants/revoke -- one-click revoke from the panel.
    Body: { session_id, kind: "reach"|"egress", scope, target }. Delegates to
    _apply_grant_revoke; the panel re-fetches after (views over canonical state)."""
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400
    status, body = _apply_grant_revoke(data)
    send_json_response(handler, body, status=status)
    return True
