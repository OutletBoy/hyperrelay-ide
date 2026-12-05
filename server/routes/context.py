"""
T7.2 Route Handlers — Context, RAG, Memory Stats

Handles: /api/rag/stats, /api/rag/status, /api/rag/config, /api/rag/delete-key,
         /api/memory/stats, /api/memory/history,
         /api/context/stats, /api/context/summarize_now, /api/context/ai-preview

4 GET + 5 POST = 9 endpoints
"""

import json
import os
import asyncio
import traceback

from server.routes.shared_state import state
from server.routes.handler_utils import send_save_error
from server.core.chat_io import load_chat_messages


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for context/RAG/memory endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/rag/stats':
        return _get_rag_stats(handler)
    elif path == '/api/rag/status':
        return _get_rag_status(handler)
    elif path == '/api/memory/stats':
        return _get_memory_stats(handler)
    elif path == '/api/memory/history':
        return _get_memory_history(handler)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for context/RAG/memory endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/rag/config':
        return _post_rag_config(handler)
    elif path == '/api/rag/delete-key':
        return _post_rag_delete_key(handler)
    elif path == '/api/context/stats':
        return _post_context_stats(handler)
    elif path == '/api/context/summarize_now':
        return _post_context_summarize_now(handler)
    elif path == '/api/context/ai-preview':
        return _post_context_ai_preview(handler)
    return False


# ───────────────────────────────────────────────────────────────────
# GET /api/rag/stats
# ───────────────────────────────────────────────────────────────────

def _get_rag_stats(handler):
    """RAG Engine Statistics."""
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    if state.rag_available:
        try:
            rag = state.get_rag_engine(state.get_active_project_root())
            stats = rag.get_stats()
            handler.wfile.write(json.dumps({"status": "active", **stats}).encode('utf-8'))
        except Exception as e:
            handler.wfile.write(json.dumps({"status": "error", "error": str(e)}).encode('utf-8'))
    else:
        handler.wfile.write(json.dumps({"status": "disabled", "reason": "RAG dependencies not installed"}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/rag/status
# ───────────────────────────────────────────────────────────────────

def _get_rag_status(handler):
    """T1.0 §3B: Comprehensive RAG status for settings UI."""
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    try:
        config_path = os.path.join(state.relay_dir, 'config.json')
        rag_cfg = {}
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            rag_cfg = config.get('rag', {})

        enabled = rag_cfg.get('enabled', True)
        has_key = bool(rag_cfg.get('openai_api_key', '').strip())
        model = rag_cfg.get('model', 'text-embedding-3-small')

        # Determine status
        indexed_files = 0
        vector_count = 0
        status = 'no_key'

        if not enabled:
            status = 'disabled'
        elif has_key and state.rag_available:
            try:
                rag = state.get_rag_engine(state.get_active_project_root())
                stats = rag.get_stats()
                indexed_files = stats.get('indexed_files', 0)
                vector_count = stats.get('total_vectors', 0)
                status = 'ready'
            except Exception:
                status = 'error'
        elif has_key and not state.rag_available:
            status = 'deps_missing'
        # else: no_key (default)

        handler.wfile.write(json.dumps({
            "enabled": enabled,
            "has_key": has_key,
            "model": model,
            "indexed_files": indexed_files,
            "vector_count": vector_count,
            "status": status,
        }).encode('utf-8'))
    except Exception as e:
        handler.wfile.write(json.dumps({"status": "error", "error": str(e)}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/memory/stats
# ───────────────────────────────────────────────────────────────────

def _get_memory_stats(handler):
    """Episodic Memory Statistics."""
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    # DEBUG: Print actual values
    print(f"🔍 [DEBUG /api/memory/stats] MEMORY_AVAILABLE={state.memory_available}, session_memory={state.session_memory}, type={type(state.session_memory)}")

    if state.memory_available and state.session_memory:
        try:
            stats = state.session_memory.get_stats()
            stats["current_cwd"] = state.active_terminal_cwd
            handler.wfile.write(json.dumps({"status": "active", **stats}).encode('utf-8'))
        except Exception as e:
            handler.wfile.write(json.dumps({"status": "error", "error": str(e)}).encode('utf-8'))
    else:
        handler.wfile.write(json.dumps({
            "status": "disabled",
            "reason": "Session Memory not initialized",
            "debug_MEMORY_AVAILABLE": state.memory_available,
            "debug_session_memory_is_none": state.session_memory is None,
            "debug_type": str(type(state.session_memory))
        }).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# GET /api/memory/history
# ───────────────────────────────────────────────────────────────────

def _get_memory_history(handler):
    """Get formatted session history (for debugging/display)."""
    handler.send_response(200)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()

    if state.memory_available and state.session_memory:
        try:
            history = state.session_memory.get_recent_history()
            handler.wfile.write(json.dumps({"status": "active", "history": history}).encode('utf-8'))
        except Exception as e:
            handler.wfile.write(json.dumps({"status": "error", "error": str(e)}).encode('utf-8'))
    else:
        handler.wfile.write(json.dumps({"status": "disabled", "reason": "Session Memory not initialized"}).encode('utf-8'))

    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/rag/config
# ───────────────────────────────────────────────────────────────────

def _post_rag_config(handler):
    """T1.0 §3B: Update RAG configuration (key and/or enabled flag)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        config_path = os.path.join(state.relay_dir, 'config.json')
        with open(config_path, 'r', encoding='utf-8-sig') as f:
            config = json.load(f)

        rag_cfg = config.get('rag', {'enabled': True, 'openai_api_key': '', 'model': 'text-embedding-3-small'})

        if 'openai_api_key' in data:
            rag_cfg['openai_api_key'] = str(data['openai_api_key']).strip()
        if 'enabled' in data:
            rag_cfg['enabled'] = bool(data['enabled'])

        config['rag'] = rag_cfg

        # Atomic write
        from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
        write_json_trusted(config_path, config, atomic=True, tmp=config_path + '.tmp',  # pathfloors item 13
                           indent=2, ensure_ascii=False)

        # Invalidate cached OpenAI client so RAG picks up the new key
        try:
            from rag_engine import invalidate_rag_client
            invalidate_rag_client()
        except Exception:
            pass

        has_key = bool(rag_cfg.get('openai_api_key', '').strip())
        status = 'ready' if has_key and rag_cfg.get('enabled', True) else 'no_key'
        print(f"💾 [RAG] Config updated (enabled={rag_cfg['enabled']}, has_key={has_key})")

        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": True, "status": status}).encode('utf-8'))
    except Exception as e:
        print(f"❌ [RAG] POST /api/rag/config error: {e}")
        send_save_error(handler, e)
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/rag/delete-key
# ───────────────────────────────────────────────────────────────────

def _post_rag_delete_key(handler):
    """T1.0 §3B: Delete RAG OpenAI API key."""
    try:
        config_path = os.path.join(state.relay_dir, 'config.json')
        with open(config_path, 'r', encoding='utf-8-sig') as f:
            config = json.load(f)

        rag_cfg = config.get('rag', {'enabled': True, 'openai_api_key': '', 'model': 'text-embedding-3-small'})
        rag_cfg['openai_api_key'] = ''
        config['rag'] = rag_cfg

        from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
        write_json_trusted(config_path, config, atomic=True, tmp=config_path + '.tmp',  # pathfloors item 13
                           indent=2, ensure_ascii=False)

        try:
            from rag_engine import invalidate_rag_client
            invalidate_rag_client()
        except Exception:
            pass

        print("🗑️ [RAG] OpenAI API key deleted")
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": True}).encode('utf-8'))
    except Exception as e:
        print(f"❌ [RAG] POST /api/rag/delete-key error: {e}")
        send_save_error(handler, e)
    return True


# ───────────────────────────────────────────────────────────────────
# POST /api/context/stats
# ───────────────────────────────────────────────────────────────────

def _post_context_stats(handler):
    """T1.2: Context Wheel — Comprehensive Token Usage API."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        model = data.get('model', 'gemini-2.0-flash-exp')

        # Sanitize chat file name
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'

        # T1.2: Use comprehensive context stats engine.
        # wheelcost (2026-09-16): re-pointed to the Rebuild engine, which arms
        # the linear tokenizer before delegating to the same computation. The
        # Stable path was super-quadratic on an unbroken run of one character
        # class (202 s on a 256,000-char message) and this route is live.
        from server.engine_rebuild.context_wheel_stats import (
            get_comprehensive_context_stats,
        )

        project_root = state.get_active_project_root()
        response = get_comprehensive_context_stats(
            project_root=project_root,
            relay_dir=state.relay_dir,
            chat_file=chat_file,
            model=model,
            chats_dir=state.chats_dir,
        )

        print(
            f"📊 [Context Wheel] "
            f"effective={response['effective_tokens']:,} / "
            f"soft={response['soft_limit']:,} "
            f"({response['percentage']:.0f}%), "
            f"{response['checkpoint_count']} checkpoints, "
            f"components: {json.dumps({k: v for k, v in response['components'].items() if v > 0})}"
        )

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps(response).encode('utf-8'))
        return True

    except Exception as e:
        print(f"❌ [Context Wheel] Error: {e}")
        traceback.print_exc()
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/context/summarize_now
# ───────────────────────────────────────────────────────────────────

def _post_context_summarize_now(handler):
    """Manual summarization trigger (Summarize Now button)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        print(f"🏛️ [Summarize Now] Request received for chat: {chat_file}")

        # Sanitize chat file name (same as /api/context/stats)
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'

        # Use workspace-aware CHATS_DIR
        chat_path = os.path.join(state.chats_dir, chat_file)
        print(f"🏛️ [Summarize Now] Looking for chat at: {chat_path}")
        print(f"🏛️ [Summarize Now] Path exists: {os.path.exists(chat_path)}")

        if not os.path.exists(chat_path):
            print(f"❌ [Summarize Now] Chat file not found!")
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": f"Chat file not found: {chat_file}", "path": chat_path}).encode('utf-8'))
            return True

        _uuid, raw_messages = load_chat_messages(chat_path)

        messages = []
        for msg in raw_messages if isinstance(raw_messages, list) else []:
            if not isinstance(msg, dict):
                continue
            normalized = dict(msg)
            if 'role' not in normalized:
                sender = normalized.get('sender', '')
                normalized['role'] = 'user' if sender == 'User' else 'assistant'
            if 'content' not in normalized or normalized.get('content') is None:
                normalized['content'] = normalized.get('message', '')
            messages.append(normalized)

        if len(messages) < 2:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Not enough messages to summarize"}).encode('utf-8'))
            return True

        # Create checkpoint using CheckpointManager
        from server.engine.checkpoint_manager import CheckpointManager

        workspace_path = state.get_active_project_root()
        checkpoint_mgr = CheckpointManager(
            workspace_path,
            model="gemini-2.0-flash-exp",
            chat_file=chat_file
        )

        # Extract goal from first user message
        goal = "Manual summarization"
        for msg in messages:
            if msg.get('role') == 'user' and msg.get('content'):
                content = msg.get('content', '')
                if isinstance(content, str):
                    goal = content[:200]
                break

        # Run async checkpoint creation
        result = asyncio.run(checkpoint_mgr.create_checkpoint(
            messages=messages,
            goal=goal,
            force=True
        ))

        print(f"🏛️ [Summarize Now] Created checkpoint #{result.get('checkpoint_number')} - saved {result.get('tokens_saved', 0):,} tokens")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "success": True,
            "checkpoint_number": result.get("checkpoint_number", 0),
            "tokens_saved": result.get("tokens_saved", 0),
            "manifest_preview": result.get("manifest", "")[:500] if result.get("manifest") else ""
        }).encode('utf-8'))
        return True

    except Exception as e:
        traceback.print_exc()
        print(f"[Summarize Now] Error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True


# ───────────────────────────────────────────────────────────────────
# POST /api/context/ai-preview
# ───────────────────────────────────────────────────────────────────

def _post_context_ai_preview(handler):
    """Returns what the AI will actually see (manifest + recent messages)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8')) if post_data else {}

        chat_file = data.get('chat', 'default.json')
        chat_file = os.path.basename(chat_file)
        if not chat_file.endswith('.json'):
            chat_file += '.json'
        chat_path = os.path.join(state.chats_dir, chat_file)

        preview = {
            "manifest": None,
            "recent_messages": [],
            "total_messages": 0
        }

        # Get manifest from checkpoint manager (using SummarizationManager alias)
        try:
            from server.engine.checkpoint_manager import CheckpointManager as SummarizationManager
            mgr = SummarizationManager(
                state.get_active_project_root(),
                model="gemini-2.0-flash-exp",
                chat_file=chat_file
            )
            if mgr.state.get('current_manifest'):
                preview["manifest"] = mgr.state.get('current_manifest')
        except Exception as e:
            print(f"[AI Preview] Checkpoint error: {e}")

        # Get last 8 messages
        if os.path.exists(chat_path):
            _uuid, history = load_chat_messages(chat_path)
            preview["total_messages"] = len(history)
            preview["recent_messages"] = history[-8:] if len(history) > 8 else history

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps(preview).encode('utf-8'))
        return True

    except Exception as e:
        print(f"[AI Preview] Error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
        return True
