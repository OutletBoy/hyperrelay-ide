"""
T7.2 Route Handler Modules — Package Init

Provides the dispatch_get/dispatch_post entry points that RelayHandler
calls at the top of do_GET/do_POST. Each domain module is tried in order;
if it returns True the request is handled, otherwise falls through to the
existing if/elif chain in server.py.
"""

import urllib.parse

# ── Domain handler modules (imported lazily in dispatchers) ──────────
# Each module exposes:
#   handle_get(handler, path, query) -> bool
#   handle_post(handler, path, data)  -> bool

from server.routes import (
    files,
    chat,
    chat_model_choice,
    chat_mutations,
    chatsync,
    agents,
    agent_keys,
    agent_key_pools,
    agent_key_detect,
    model_list,
    identity,
    heartbeat,
    settings,
    staging,
    learning,
    dreams,
    skills,
    context,
    roles,
    makeup,
    makeup_prompts,
    persona,
    checkpoints,
    artifacts,
    external_ai,
    engine_rebuild,
    local_runtime_detect,
    engine_rebuild_agent_capabilities,
    engine_rebuild_revert,
    engine_rebuild_web_search_delegate,
    misc,
    security,
    terminal,
    sre_prompts,
    cost,
    autopilot,
    claude_code_mgmt,
    overtime,
    presets,
    phonemode,
    localvoice,
    chat_attachments,
    one_engine,
    work,
    session_mode,
)

# Ordered dispatch tables — checked top-to-bottom.
# Prefix → module.  More-specific prefixes MUST come before less-specific.
_GET_DISPATCH = [
    ("/api/files",        files),
    ("/api/tools/search", files),
    ("/api/history",      chat),
    ("/api/chatsync",     chatsync),
    # modeldefaults-b: per-chat model choices (explicit rows in GET and POST).
    ("/api/chat-model-choice", chat_model_choice),
    ("/api/chats",        chat),
    ("/api/chat/",        chat),
    # settingslift S4: the saved-key list; more specific than /api/agents.
    ("/api/agents/keys",  agent_keys),
    # keypool-b1: key pools, under their own prefix (fold 7); rows in all three tables.
    ("/api/key-pools",    agent_key_pools),
    ("/api/agent/",       agents),
    ("/api/agents",       agents),
    # modelcache MC-1: the saved model list every picker opens from. Explicit
    # rows in BOTH tables (the cd59c862 GET-vs-POST lesson).
    ("/api/models/",      model_list),
    ("/api/identity",     identity),
    ("/api/heartbeat",    heartbeat),
    ("/api/roster/",      agents),
    ("/api/config",       settings),
    ("/api/relay/config", settings),
    ("/api/user_rules",   settings),
    ("/api/customizations", settings),
    ("/api/cleanup/",     settings),
    ("/api/staging",      staging),
    ("/api/checkpoints",  checkpoints),
    ("/api/learning",     learning),
    ("/api/dreams",       dreams),
    ("/api/skills",       skills),
    ("/api/mcp/",         skills),
    ("/api/rag/",         context),
    ("/api/memory/",      context),
    ("/api/context/",     context),
    ("/api/roles",        roles),
    # aimakeup-a: the soul/dreams documents and the personality library
    # (rows in all three tables; the module returns False for other paths).
    ("/api/makeup/",      makeup),
    ("/api/personalities", makeup),
    # aimakeup-b1: the person's prompts library (rows in all three tables).
    ("/api/prompts",      makeup_prompts),
    # persona-b1: the person's personas, roles and personalities -- one row per family
    # (routes/persona.py ROUTE_HEADS; each walled in confinement/person_only_routes.py;
    # tests/test_persona_b1.py holds the three lists equal). Rows in GET and POST.
    ("/api/persona/places", persona),
    ("/api/persona/personas", persona),
    ("/api/persona/roles",  persona),
    ("/api/persona/personalities", persona),
    ("/api/persona/move",   persona),
    ("/api/persona/folders", persona),
    ("/api/persona/home",   persona),
    ("/api/persona/bind",   persona),
    ("/api/persona/undo",   persona),
    ("/api/persona/open",   persona),
    ("/api/persona/reveal", persona),
    ("/api/persona/dryrun", persona),
    ("/api/persona/file",   persona),
    # toolsfirst S3: a chat's todos and background tasks (GET snapshot, POST stop).
    ("/api/work/",        work),
    ("/api/artifacts",    artifacts),
    ("/api/soul",         learning),
    ("/api/memories",     learning),
    ("/api/cost/",        cost),
    ("/api/autopilot/",  autopilot),
    ("/api/overtime/",   overtime),
    ("/api/presets/",     presets),
    # Phone mode: the switch in the toolbar. Explicit rows in BOTH tables (the
    # cd59c862 lesson -- GET and POST are separate tables and a route in one
    # only 404s on half its surface). Every path under it is loopback-only; the
    # module itself enforces that, not this table.
    ("/api/phonemode",    phonemode),
    # Settings > Speech PC voice (localvoice): rows in BOTH tables.
    ("/api/localvoice",   localvoice),
    ("/api/health",       misc),
    ("/api/stats",        misc),
    ("/api/ide/",         misc),
    ("/api/project/",     misc),
    ("/api/sre-prompts/", sre_prompts),
    ("/api/claude-code/", claude_code_mgmt),
    ("/api/engine-rebuild/agent-capabilities/", engine_rebuild_agent_capabilities),
    # Singular prefix intentionally serves the PLURAL GET (.../web-search-delegates)
    # via startswith; the same prefix exact-matches the singular POST in _POST_DISPATCH.
    ("/api/engine-rebuild/web-search-delegate", engine_rebuild_web_search_delegate),
    # T1-e1 T5 active-grants indicator GET. Explicit row in BOTH tables (the
    # cd59c862 lesson: GET+POST are SEPARATE tables; the A3 GET once 404'd while
    # its POST worked). The generic engine-rebuild catch below would also route
    # it, but the explicit row is the self-documenting registration + tripwire
    # anchor (tests/test_grant_ux_payload.py asserts both tables route these).
    ("/api/engine-rebuild/grants", engine_rebuild),
    # Audit decision-history GET (approval-surface slice T1). Explicit row for the
    # same reason as the grants row above (the cd59c862 GET-vs-POST table lesson);
    # GET-only -- there is no POST counterpart.
    ("/api/engine-rebuild/audit", engine_rebuild),
    # toolsfirst S5 fix-1: a chat's mode on the server and who set it (GET only;
    # the page reads it on opening a chat). Before the generic catch below.
    ("/api/engine-rebuild/session-mode", session_mode),
    # Generic engine-rebuild GET catch (A3 a3-config; LA-caught 2026-07-19: handle_get
    # existed but was unrouted -- GET 404'd while the POST row below worked). MUST sit
    # AFTER the more-specific engine-rebuild rows above; the module returns False for
    # every other path, so unmatched GETs still fall through to the server.py chain.
    ("/api/engine-rebuild/", engine_rebuild),
]

_POST_DISPATCH = [
    ("/api/files",            files),
    ("/api/send",             chat),
    # phonesend-3: a send while an answer arrives steers it (GET row above too)
    ("/api/chatsync",         chatsync),
    ("/api/save_partial",     chat),
    ("/api/broadcast",        chat),
    # modeldefaults-b: per-chat model choices (explicit rows in GET and POST).
    ("/api/chat-model-choice", chat_model_choice),
    ("/api/chats",            chat),
    ("/api/chat/edit",        chat_mutations),
    ("/api/chat/regenerate",  chat_mutations),
    ("/api/chat/",            chat),
    ("/api/revert",           chat_mutations),
    # Epic B B4-ii add-flow: more-specific than the generic /api/agents catch,
    # so these MUST precede it (dispatch matches top-to-bottom via startswith).
    ("/api/agents/detect-key",           agent_key_detect),
    ("/api/agents/refresh-capabilities", agent_key_detect),
    # settingslift S4: saved keys and the server-side share (no key in any answer).
    ("/api/agents/keys/",                agent_keys),
    ("/api/agents/share-key",            agent_keys),
    ("/api/key-pools/",                  agent_key_pools),
    ("/api/models/",                     model_list),
    ("/api/agent/",           agents),
    ("/api/agents",           agents),
    ("/api/identity",         identity),
    ("/api/heartbeat",        heartbeat),
    ("/api/config",           settings),
    ("/api/user_rules",       settings),
    ("/api/customizations",   settings),
    ("/api/cleanup/",         settings),
    # oneengine-a: the relay trigger ran the old engine (server.py fell through
    # to its route handler). Refused here, ahead of the generic /api/relay/ row.
    ("/api/relay/trigger",    one_engine),
    ("/api/relay/",           misc),
    ("/api/staging/",         staging),
    ("/api/checkpoints/",     checkpoints),
    ("/api/learning",         learning),
    ("/api/dreams",           dreams),
    ("/api/skills",           skills),
    ("/api/mcp/",             skills),
    ("/api/rag/",             context),
    ("/api/context/",         context),
    ("/api/roles",            roles),
    ("/api/makeup/",          makeup),
    ("/api/personalities",    makeup),
    ("/api/prompts",          makeup_prompts),
    # persona-b1: one row per family, as in the GET table
    ("/api/persona/places", persona),
    ("/api/persona/personas", persona),
    ("/api/persona/roles",  persona),
    ("/api/persona/personalities", persona),
    ("/api/persona/move",   persona),
    ("/api/persona/folders", persona),
    ("/api/persona/home",   persona),
    ("/api/persona/bind",   persona),
    ("/api/persona/undo",   persona),
    ("/api/persona/open",   persona),
    ("/api/persona/reveal", persona),
    ("/api/persona/dryrun", persona),
    ("/api/persona/file",   persona),
    ("/api/work/",           work),           # toolsfirst S3: the person's Stop
    ("/api/artifact/",        artifacts),
    ("/api/security",         security),
    ("/api/soul",             learning),
    ("/api/soul/",            learning),
    ("/api/memories",         learning),
    ("/api/engine-rebuild/revert/", engine_rebuild_revert),
    ("/api/engine-rebuild/web-search-delegate", engine_rebuild_web_search_delegate),
    # B5-ii-d verify-models POST: MUST precede the catch-all (dispatch matches
    # top-to-bottom via startswith -- below the catch-all this row is dead). The
    # module's handle_post returns False for any tail other than verify-models,
    # so unrelated agent-capabilities POSTs still fall through to the catch-all.
    ("/api/engine-rebuild/agent-capabilities/", engine_rebuild_agent_capabilities),
    # B6-a2 local-runtime classification probe: more-specific than the generic
    # engine-rebuild catch below, so it MUST precede it (startswith, top-to-bottom).
    ("/api/engine-rebuild/local-runtimes/", local_runtime_detect),
    # T1-e1 T5 grant-revoke POST. Explicit row in BOTH tables (see the GET note
    # above) -- more-specific than the generic engine-rebuild catch, so it MUST
    # precede it (startswith, top-to-bottom).
    ("/api/engine-rebuild/grants/revoke", engine_rebuild),
    ("/api/engine-rebuild/",  engine_rebuild),
    ("/api/external_ai",      external_ai),
    ("/api/upload_image",     misc),
    # dropmention: a file dropped into the chat box is kept inside the
    # project so its @-mention names a real file. Exact-path module.
    ("/api/chat-attachments", chat_attachments),
    ("/api/snapshot",         misc),
    ("/api/track_edit",       misc),
    # Same prefix as the GET row, deliberately: the module owns the whole
    # /api/phonemode surface and returns False for anything else, so unmatched
    # POSTs still fall through to the server.py chain.
    ("/api/phonemode",        phonemode),
    ("/api/localvoice",       localvoice),
    ("/api/terminal",         terminal),
    ("/api/project/",         misc),
    ("/api/server/",          misc),
    ("/api/ide/",             misc),
    ("/api/autopilot/",       autopilot),
    ("/api/overtime/",        overtime),
    ("/api/presets/",         presets),
    ("/api/sre-prompts/",     sre_prompts),
    ("/api/claude-code/",     claude_code_mgmt),
]

_DELETE_DISPATCH = [
    ("/api/user_rules",       settings),
    ("/api/skills/quarantine", skills),
    ("/api/key-pools/",       agent_key_pools),
    ("/api/personalities/",   makeup),
    ("/api/prompts/",         makeup_prompts),
]


def dispatch_get(handler):
    """Try extracted route handlers for a GET request.

    Returns True if the request was handled, False to fall through
    to the existing server.py if/elif chain.
    """
    raw_path = handler.path or ""
    parsed = urllib.parse.urlparse(raw_path)
    path = parsed.path
    query = urllib.parse.parse_qs(parsed.query)

    for prefix, module in _GET_DISPATCH:
        if path.startswith(prefix) or path == prefix:
            if module.handle_get(handler, path, query):
                return True

    return False


def dispatch_post(handler):
    """Try extracted route handlers for a POST request.

    Returns True if the request was handled, False to fall through
    to the existing server.py if/elif chain.
    """
    path = handler.path or ""

    for prefix, module in _POST_DISPATCH:
        if path.startswith(prefix) or path == prefix:
            if module.handle_post(handler, path):
                return True

    return False


def dispatch_delete(handler):
    """Try extracted route handlers for a DELETE request.

    Returns True if the request was handled, False to fall through
    to the existing server.py if/elif chain.
    """
    path = handler.path or ""

    for prefix, module in _DELETE_DISPATCH:
        if path.startswith(prefix) or path == prefix:
            if module.handle_delete(handler, path):
                return True

    return False
