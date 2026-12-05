"""
T7.2 Phase 6 — Chat Mutation Endpoints

Handles POST: /api/chat/edit, /api/chat/regenerate,
             /api/revert/preview, /api/revert

Thin dispatch shell over the extracted mutation route modules.
"""

from server.routes import chat_mutation_editing, chat_mutation_preview, chat_mutation_revert
from server.routes.chat_helpers import reset_runtime_state_after_history_mutation


def _post_chat_edit(handler):
    chat_mutation_editing.reset_runtime_state_after_history_mutation = reset_runtime_state_after_history_mutation
    return chat_mutation_editing._post_chat_edit(handler)


def _post_chat_regenerate(handler):
    chat_mutation_editing.reset_runtime_state_after_history_mutation = reset_runtime_state_after_history_mutation
    return chat_mutation_editing._post_chat_regenerate(handler)


def _post_revert_preview(handler):
    return chat_mutation_preview._post_revert_preview(handler)


def _post_revert(handler):
    chat_mutation_revert.reset_runtime_state_after_history_mutation = reset_runtime_state_after_history_mutation
    return chat_mutation_revert._post_revert(handler)


def handle_post(handler, path):
    """Handle POST requests for chat mutation endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/chat/edit':
        return _post_chat_edit(handler)
    elif path == '/api/chat/regenerate':
        return _post_chat_regenerate(handler)
    elif path == '/api/revert/preview':
        return _post_revert_preview(handler)
    elif path == '/api/revert':
        return _post_revert(handler)
    return False
