from __future__ import annotations

import os
from typing import Any, Dict

from server.engine.identity import (
    DreamsConflictError,
    DreamsMutationForbiddenError,
    find_dreams_audit_entry_by_ts,
    load_dreams_audit_entries,
    load_identity_runtime_settings,
    load_or_init_dreams,
    resolve_dreams_audit_path,
    rollback_dreams,
    save_dreams_markdown,
)
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state


def handle_get(handler, path, query):
    if path == "/api/dreams":
        return _get_dreams(handler)
    if path == "/api/dreams/audit":
        return _get_dreams_audit(handler)
    return False


def handle_post(handler, path):
    if path == "/api/dreams":
        return _post_dreams(handler)
    if path == "/api/dreams/rollback":
        return _post_dreams_rollback(handler)
    return False


def _get_dreams(handler):
    try:
        stored = load_or_init_dreams()
        settings = load_identity_runtime_settings(state.relay_dir)
        audit_path = resolve_dreams_audit_path()
        send_json_response(
            handler,
            {
                "ok": True,
                "dreams_markdown": stored.markdown_text,
                "hash": stored.content_hash,
                "storage_path": stored.storage_path,
                "audit_available": os.path.isfile(audit_path),
                "requires_v2_prompt": True,
                "dreams_enabled": settings.dreams_enabled,
                "compiled": _compiled_to_dict(stored),
            },
        )
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True


def _get_dreams_audit(handler):
    try:
        entries = load_dreams_audit_entries(limit=50)
        send_json_response(
            handler,
            {
                "ok": True,
                "entries": entries,
                "count": len(entries),
            },
        )
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True


def _post_dreams(handler):
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        markdown_text = data.get("markdown_text")
        if not isinstance(markdown_text, str) or not markdown_text.strip():
            send_json_response(
                handler,
                {
                    "ok": False,
                    "error": "validation_error",
                    "message": "markdown_text is required.",
                },
                status=400,
            )
            return True
        actor = str(data.get("actor") or "user")
        expected_hash = data.get("expected_hash")
        reason = str(data.get("reason") or "Dreams updated via UI")
        result = save_dreams_markdown(
            markdown_text,
            expected_hash=expected_hash,
            actor=actor,
            reason=reason,
        )
        send_json_response(
            handler,
            {
                "ok": True,
                "changed": result.changed,
                "hash": result.document.content_hash,
                "storage_path": result.document.storage_path,
                "compiled": _compiled_to_dict(result.document),
            },
        )
    except DreamsMutationForbiddenError as exc:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "forbidden",
                "message": str(exc),
            },
            status=403,
        )
    except DreamsConflictError as exc:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "conflict",
                "message": str(exc),
                "current_hash": exc.current_hash,
            },
            status=409,
        )
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True


def _post_dreams_rollback(handler):
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        audit_ts = str(data.get("audit_ts") or "")
        if not audit_ts:
            send_json_response(
                handler,
                {
                    "ok": False,
                    "error": "validation_error",
                    "message": "audit_ts is required.",
                },
                status=400,
            )
            return True
        if find_dreams_audit_entry_by_ts(audit_ts) is None:
            send_json_response(
                handler,
                {
                    "ok": False,
                    "error": "rollback_failed",
                    "message": "No matching audit entry was found.",
                },
                status=400,
            )
            return True
        result = rollback_dreams(audit_ts, actor="user")
        send_json_response(
            handler,
            {
                "ok": True,
                "hash": result.document.content_hash,
                "storage_path": result.document.storage_path,
                "compiled": _compiled_to_dict(result.document),
                "rolled_back_ts": audit_ts,
            },
        )
    except DreamsMutationForbiddenError as exc:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "forbidden",
                "message": str(exc),
            },
            status=403,
        )
    except DreamsConflictError as exc:
        send_json_response(
            handler,
            {
                "ok": False,
                "error": "conflict",
                "message": str(exc),
                "current_hash": exc.current_hash,
            },
            status=409,
        )
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True


def _compiled_to_dict(stored) -> Dict[str, Any]:
    compiled = stored.compiled
    return {
        "version": compiled.document.version,
        "last_updated": compiled.document.last_updated,
        "contributors": list(compiled.document.contributors),
        "mission": compiled.document.mission,
        "technical_north_stars": list(compiled.document.technical_north_stars),
        "quality_standards": list(compiled.document.quality_standards),
        "product_vision": list(compiled.document.product_vision),
        "inspirations": list(compiled.document.inspirations),
        "token_estimate": compiled.token_estimate,
        "source_hash": compiled.source_hash,
        "signals": [
            {
                "category": signal.category,
                "text": signal.text,
                "weight": signal.weight,
                "tags": list(signal.tags),
            }
            for signal in compiled.signals
        ],
    }
