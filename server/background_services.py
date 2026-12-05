"""The optional things the IDE starts in the background, and survives without.

Two of them, and each is allowed to fail without taking the IDE down:

* the deep-context search engine, indexing the project on its own thread;
* the skill ecosystem -- a watcher on the skill folders so an edit is picked
  up without a restart, plus the MCP servers marked auto-start.

The Telegram bridge is retired (Tailscale is how a phone reaches the IDE) and
nothing here starts it, whatever an old ``relay/config.json`` says.

Lifted out of ``server.py`` on 2026-09-16 (serverbody).  The logic is
unchanged, including every message it prints.  What changed is that these
used to read ``server.py``'s module globals and now take arguments: a caller
has to say which ``relay/``, which project and which port, which is also what
makes them testable without starting an IDE.

>>> A FAILURE HERE IS NOT FATAL AND MUST NOT BECOME FATAL. Each block keeps
    its own try/except and its own non-fatal message. The IDE has to come up
    for someone with no API key and no MCP servers. <<<

>>> THEY START AFTER THE IDE IS LISTENING, NEVER BEFORE (fastboot,
    2026-09-22). ``server.main()`` calls ``start_after_listen()`` once the
    socket is bound, and both starters run on one background thread. Before
    this, each auto-start MCP server held the first page back by ~0.5 s and
    the music engine's import by ~0.9 s. Enforced by
    ``tests/test_fastboot_launcher_start.py``. <<<
"""
import json
import os
import threading
from pathlib import Path

#: The running skill-folder watcher, so it can be found after it is started.
skill_file_watcher = None


def _initialize_music_engine(api_key):
    """Load the music engine only now, when there is a key to give it.

    Importing it pulls in google.genai (~0.9 s), which is why server.py no
    longer imports it before it listens."""
    from server.music_engine import initialize_music_engine
    return initialize_music_engine(api_key)


def _start_model_list_timer():
    """The periodic refresh of the saved model lists (modelcache MC-1)."""
    from server.routes.model_list import start_timer
    start_timer()


#: persona-movefix: a server a test starts reads its relay folder from where it was
#: started -- in the main tree, the person's own -- so it must never run the move there
#: (its record would name the test's throwaway home). The test harness and
#: tests/conftest.py set this to ``off``; the person's own IDE never does.
PERSONA_MOVE_SWITCH = "HYPERRELAY_PERSONA_MOVE"


def _persona_move_off():
    return os.environ.get(PERSONA_MOVE_SWITCH, "").strip().lower() in ("off", "0", "false", "no")


def start_after_listen(relay_dir, project_root, skills_project_root,
                       bundled_skills_dir, rag_engine=None, agent_manager=None,
                       music_engine=_initialize_music_engine,
                       model_list_timer=None, persona_move=False):
    """Start every background service on one thread, and return that thread.

    Called by ``server.main()`` once the IDE is listening. The starters run
    in the order they always did; one failing does not stop the others.
    ``model_list_timer`` (modelcache MC-1) keeps the saved model lists fresh;
    it defaults to ``_start_model_list_timer``; pass False to skip it.
    ``persona_move`` (persona b1): run, or finish, the move of today's souls, dreams,
    personalities and roles into the persona home -- only the real server asks (a test's
    temporary relay folder must never move files into the person's home), and not even
    the real server when ``HYPERRELAY_PERSONA_MOVE=off`` (every server a test starts)."""
    if model_list_timer is None:
        model_list_timer = _start_model_list_timer
    def _start_all():
        try:   # toolsfirst S3: tasks a server that died left running are reported lost
            from server.engine_rebuild import bg_tasks
            bg_tasks.recover_at_start(relay_dir)
        except Exception as e:
            print(f"[Background] Background task recovery failed (non-fatal): "
                  f"{type(e).__name__}")
        if persona_move and _persona_move_off():
            print(f"[Background] Persona move off for this server ({PERSONA_MOVE_SWITCH}=off)",
                  flush=True)
        elif persona_move:
            try:
                from server.engine_rebuild.persona import migrate
                migrate.run(relay_dir, migrate.profiles_from(
                    agent_manager(relay_dir) if callable(agent_manager) else agent_manager))
            except Exception as e:
                print(f"[Background] Persona move failed (non-fatal; it runs again next "
                      f"start): {type(e).__name__}")
        try:
            start_search_and_music(relay_dir, project_root, rag_engine=rag_engine,
                                   agent_manager=agent_manager,
                                   music_engine=music_engine)
        except Exception as e:
            print(f"⚠️ [Background] Search/music start failed (non-fatal): {e}")
        try:
            start_skill_ecosystem(relay_dir, skills_project_root, bundled_skills_dir)
        except Exception as e:
            print(f"⚠️ [Background] Skill ecosystem start failed (non-fatal): {e}")
        if model_list_timer:
            try:
                model_list_timer()
            except Exception as e:
                print(f"[Background] Model list timer start failed (non-fatal): "
                      f"{type(e).__name__}")

    thread = threading.Thread(target=_start_all, daemon=True,
                              name="background-services")
    thread.start()
    return thread

def start_search_and_music(relay_dir, project_root, rag_engine=None,
                           agent_manager=None, music_engine=None):
    """Index the project in the background, and wire up music if there is a key.

    ``rag_engine``, ``agent_manager`` and ``music_engine`` are the callables
    server.py imported at startup, or None when that engine is not installed
    on this machine. None is an ordinary case, not an error.
    """
    # 🧠 Initialize RAG Engine in background thread (non-blocking)
    if rag_engine:
        print("🧠 Starting Deep Context RAG Engine...")
        # The engine starts in its own background thread
        threading.Thread(target=lambda: rag_engine(project_root), daemon=True).start()
    else:
        print("⚠️ RAG Engine disabled - running without deep context")

    # 🎵 Phase 38: Initialize Music Engine with Gemini API key
    try:
        config_path = os.path.join(relay_dir, 'config.json')
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)

            # Try to get API key from any Google/Gemini agent
            roster = agent_manager(relay_dir)._roster

            google_api_key = None
            # roster is a dict with 'agents' key containing array
            agents_list = roster.get('agents', []) if isinstance(roster, dict) else []
            for agent_data in agents_list:
                if isinstance(agent_data, dict):
                    if agent_data.get('provider') == 'google' and agent_data.get('api_key'):
                        google_api_key = agent_data['api_key']
                        print(f"🔑 [Music] Found Google API key from agent: {agent_data.get('name', 'unknown')}")
                        break

            if google_api_key:
                if music_engine and music_engine(google_api_key):
                    print("✅ [Music] Music Engine initialized with Google API key")
                else:
                    print("⚠️ [Music] Music Engine initialization failed")
            else:
                print("⚠️ [Music] No Google API key found - music generation disabled")
        else:
            print("⚠️ [Music] Config not found - music generation disabled")
    except Exception as e:
        print(f"⚠️ [Music] Initialization error: {e}")


def start_skill_ecosystem(relay_dir, project_root, bundled_skills_dir):
    """Pick up skill edits without a restart, and start the MCP servers.

    ``bundled_skills_dir`` is passed in rather than worked out from this
    file's own location: the skills ship beside server.py at the repo root,
    and this module does not live there.
    """
    global skill_file_watcher

    # ════════════════════════════════════════════════════════════════
    # SKILL ECOSYSTEM: File Watcher + MCP Auto-Start
    # ════════════════════════════════════════════════════════════════
    skill_file_watcher = None
    try:
        from pathlib import Path as _P
        from server.engine.skill_watcher import SkillFileWatcher
        from server.engine_rebuild.skill_loader import invalidate_snapshot

        _watcher_dirs = []
        if project_root:
            _skills_path = _P(project_root) / ".pinpals" / "skills"
            _skills_path.mkdir(parents=True, exist_ok=True)
            _watcher_dirs.append(_skills_path)

        # Bundled skills dir (read-only, ships with HyperRelay)
        _bundled_path = _P(bundled_skills_dir)
        if _bundled_path.is_dir():
            _watcher_dirs.append(_bundled_path)

        if _watcher_dirs:
            def _on_skills_changed(version):
                invalidate_snapshot()
                print(f"🔄 [Skill Ecosystem] Snapshot invalidated (v{version})")

            skill_file_watcher = SkillFileWatcher(
                skill_dirs=_watcher_dirs,
                on_change=_on_skills_changed,
            )
            skill_file_watcher.start()
    except Exception as _watcher_err:
        print(f"⚠️ [Skill Ecosystem] File watcher init failed (non-fatal): {_watcher_err}")

    try:
        from pathlib import Path as _P
        from server.engine.mcp_client import start_auto_start_servers
        _mcp_config_path = _P(relay_dir) / "config.json"
        _mcp_started = start_auto_start_servers(_mcp_config_path)
        print(f"🔌 [MCP] Auto-started {len(_mcp_started) if _mcp_started else 0} MCP server(s)")
    except Exception as _mcp_err:
        print(f"⚠️ [MCP] Auto-start failed (non-fatal): {_mcp_err}")
