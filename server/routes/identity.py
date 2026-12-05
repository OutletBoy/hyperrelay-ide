from __future__ import annotations

import os
from typing import Any, Dict

from server.engine.identity import (
    DreamsConflictError,
    DreamsMutationForbiddenError,
    load_identity_runtime_settings,
    load_or_init_dreams,
    resolve_dreams_audit_path,
    save_dreams_markdown,
)
from server.engine.identity.profile_import import (
    apply_profile_import,
    pick_source_project,
    preview_profile_import,
)
from server.engine.identity.profile_store import (
    clone_profile,
    create_profile,
    list_profile_summaries,
    load_profile_detail,
    save_profile_document,
)
from server.engine.identity.project_store import load_or_init_project_document, save_project_document
from server.engine.identity.store_utils import (
    IdentityConflictError,
    IdentityMutationForbiddenError,
    IdentityValidationError,
)
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state


IDENTITY_PREFIX = "/api/identity"
PROFILES_PREFIX = f"{IDENTITY_PREFIX}/profiles"
IMPORT_PREFIX = f"{PROFILES_PREFIX}/import"



def handle_get(handler, path, query):
    if path == PROFILES_PREFIX:
        return _get_profiles(handler)
    if path == f"{IDENTITY_PREFIX}/project":
        return _get_project(handler)
    if path == f"{IDENTITY_PREFIX}/dreams":
        return _get_dreams(handler)
    if path.startswith(f"{PROFILES_PREFIX}/") and not path.startswith(f"{IMPORT_PREFIX}/"):
        profile_id = path[len(PROFILES_PREFIX) + 1 :]
        return _get_profile_detail(handler, profile_id)
    return False



def handle_post(handler, path):
    if path == f"{PROFILES_PREFIX}/create":
        return _post_create_profile(handler)
    if path == f"{PROFILES_PREFIX}/clone":
        return _post_clone_profile(handler)
    if path == f"{PROFILES_PREFIX}/document":
        return _post_profile_document(handler)
    if path == f"{IMPORT_PREFIX}/pick-source":
        return _post_pick_import_source(handler)
    if path == f"{IMPORT_PREFIX}/preview":
        return _post_preview_import(handler)
    if path == f"{IMPORT_PREFIX}/apply":
        return _post_apply_import(handler)
    if path == f"{IDENTITY_PREFIX}/project":
        return _post_project(handler)
    if path == f"{IDENTITY_PREFIX}/dreams":
        return _post_dreams(handler)
    return False



def _get_profiles(handler):
    try:
        profiles = list_profile_summaries(relay_dir=state.relay_dir)
        send_json_response(handler, {"ok": True, "profiles": profiles})
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _get_profile_detail(handler, profile_id: str):
    try:
        profile = load_profile_detail(profile_id, relay_dir=state.relay_dir)
        send_json_response(handler, {"ok": True, "profile": profile})
    except IdentityValidationError as exc:
        send_json_response(
            handler,
            {"ok": False, "error": "not_found", "message": str(exc)},
            status=404,
        )
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_create_profile(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        profile = create_profile(
            profile_id=data.get("profile_id"),
            name=data.get("name"),
            description=str(data.get("description") or ""),
            relay_dir=state.relay_dir,
        )
        send_json_response(handler, {"ok": True, "profile": profile})
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_clone_profile(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        profile = clone_profile(
            source_profile_id=data.get("source_profile_id"),
            target_profile_id=data.get("target_profile_id"),
            name=data.get("name"),
            description=str(data.get("description") or ""),
            relay_dir=state.relay_dir,
        )
        send_json_response(handler, {"ok": True, "profile": profile})
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_profile_document(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        document = save_profile_document(
            profile_id=data.get("profile_id"),
            category=data.get("category"),
            markdown_text=str(data.get("markdown_text") or ""),
            expected_hash=data.get("expected_hash"),
            relay_dir=state.relay_dir,
            actor=str(data.get("actor") or "user"),
        )
        send_json_response(handler, {"ok": True, "document": document})
    except IdentityMutationForbiddenError as exc:
        _send_forbidden(handler, str(exc))
    except IdentityConflictError as exc:
        _send_conflict(handler, str(exc), exc.current_hash)
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_pick_import_source(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        payload = pick_source_project(
            active_project_root=state.get_active_project_root(),
            tkinter_available=bool(getattr(state, "tkinter_available", False)),
            source_project_path=data.get("source_project_path"),
        )
        send_json_response(handler, {"ok": True, **payload})
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_preview_import(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        preview = preview_profile_import(
            current_project_root=state.get_active_project_root(),
            source_project_path=str(data.get("source_project_path") or ""),
            source_profile_id=data.get("source_profile_id"),
            target_mode=data.get("target_mode"),
            target_profile_id=data.get("target_profile_id"),
            bind_agent_id=data.get("bind_agent_id"),
            relay_dir=state.relay_dir,
        )
        send_json_response(handler, {"ok": True, "preview": preview})
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_apply_import(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        result = apply_profile_import(
            current_project_root=state.get_active_project_root(),
            source_project_path=str(data.get("source_project_path") or ""),
            source_profile_id=data.get("source_profile_id"),
            target_mode=data.get("target_mode"),
            target_profile_id=data.get("target_profile_id"),
            bind_agent_id=data.get("bind_agent_id"),
            relay_dir=state.relay_dir,
        )
        send_json_response(handler, {"ok": True, **result})
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _get_project(handler):
    try:
        payload = load_or_init_project_document(state.get_active_project_root())
        send_json_response(handler, {"ok": True, **payload})
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_project(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        payload = save_project_document(
            state.get_active_project_root(),
            project_payload=data.get("project") or {},
            expected_hash=data.get("expected_hash"),
            actor=str(data.get("actor") or "user"),
        )
        send_json_response(handler, {"ok": True, **payload})
    except IdentityMutationForbiddenError as exc:
        _send_forbidden(handler, str(exc))
    except IdentityConflictError as exc:
        _send_conflict(handler, str(exc), exc.current_hash)
    except IdentityValidationError as exc:
        _send_validation_error(handler, str(exc))
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _get_dreams(handler):
    try:
        stored = load_or_init_dreams()
        settings = load_identity_runtime_settings(state.relay_dir)
        send_json_response(
            handler,
            {
                "ok": True,
                "dreams_markdown": stored.markdown_text,
                "hash": stored.content_hash,
                "storage_path": stored.storage_path,
                "audit_available": os.path.isfile(resolve_dreams_audit_path()),
                "requires_v2_prompt": True,
                "dreams_enabled": settings.dreams_enabled,
                "compiled": _compiled_to_dict(stored),
            },
        )
    except Exception as exc:
        send_json_error(handler, str(exc))
    return True



def _post_dreams(handler):
    try:
        data = _read_required_json(handler)
        if data is None:
            return True
        markdown_text = str(data.get("markdown_text") or "")
        if not markdown_text.strip():
            _send_validation_error(handler, "markdown_text is required.")
            return True
        result = save_dreams_markdown(
            markdown_text,
            expected_hash=data.get("expected_hash"),
            actor=str(data.get("actor") or "user"),
            reason=str(data.get("reason") or "Dreams updated via UI"),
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
        _send_forbidden(handler, str(exc))
    except DreamsConflictError as exc:
        _send_conflict(handler, str(exc), exc.current_hash)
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



def _read_required_json(handler) -> dict[str, Any] | None:
    data = read_json_body(handler)
    if data is None:
        return None
    if not isinstance(data, dict):
        _send_validation_error(handler, "JSON body must be an object.")
        return None
    return data



def _send_validation_error(handler, message: str) -> None:
    send_json_response(
        handler,
        {"ok": False, "error": "validation_error", "message": message},
        status=400,
    )



def _send_forbidden(handler, message: str) -> None:
    send_json_response(
        handler,
        {"ok": False, "error": "forbidden", "message": message},
        status=403,
    )



def _send_conflict(handler, message: str, current_hash: str) -> None:
    send_json_response(
        handler,
        {"ok": False, "error": "conflict", "message": message, "current_hash": current_hash},
        status=409,
    )
