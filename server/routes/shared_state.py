"""
T7.2 Shared State — Centralized server-wide state container.

Route handler modules import from here instead of reaching back into the
server.py module namespace.  Populated by server.py at startup via
``initialize_shared_state()``.

Usage in route modules::

    from server.routes.shared_state import state
    chats_dir = state.chats_dir
"""


class ServerState:
    """Mutable server-wide state singleton.

    All fields are set by ``initialize_shared_state()`` in server.py
    after the corresponding globals have been initialized.
    """

    # ── Immutable paths (set once at startup) ────────────────────────
    asset_root: str = ""
    user_data_path: str = ""
    relay_dir: str = ""
    attachments_dir: str = ""
    snapshots_dir: str = ""
    port: int = 8080

    # ── Immutable startup snapshot ──────────────────────────────────
    project_root: str = ""          # Startup PROJECT_ROOT (terminal safety boundary)
    server_started_at: float = 0.0  # time.time() at server start
    max_image_size: int = 5 * 1024 * 1024  # 5 MB
    allowed_extensions: set = None  # {'.png', '.jpg', ...}

    # ── Mutable paths (updated on project switch) ────────────────────
    chats_dir: str = ""
    active_project_root: str = ""
    active_terminal_cwd: str = ""

    # ── Workspace lifecycle gate ─────────────────────────────────────
    needs_project: bool = False
    project_uuid: str = ""

    # ── Queue paths (legacy command routing) ───────────────────────────
    windsurf_queue: str = ""
    antigravity_queue: str = ""

    # ── Engine singletons (populated at startup) ─────────────────────
    session_memory = None
    rag_available: bool = False
    memory_available: bool = False
    agentic_core_available: bool = False

    # ── Reference to module-level helpers that live in server.py ─────
    # These are function references, set during initialize_shared_state().
    get_active_project_root = None
    get_project_id = None
    get_workspace_dir = None
    get_agent_manager = None
    get_rag_engine = None
    get_checkpoint_manager = None
    get_search_engine = None
    record_outbound_request = None
    is_safe_path = None  # (basedir, path) -> bool
    switch_project = None  # (new_path) -> (bool, str)
    get_outbound_stats_snapshot = None  # () -> dict

    # ── Phase 7 agent/external_ai helpers ──────────────────────────────
    create_route_handler = None   # (project_root, relay_dir, chats_dir) -> AgentRouteHandler
    get_feature_flags = None      # (relay_dir) -> FeatureFlags
    set_active_agent_state = None # (relay_dir, port, agent_id, ...) -> dict
    build_file_context = None     # (message) -> (original_message, context_string)
    get_file_tree = None          # (startpath, max_depth=3) -> str
    extract_gemini_response = None      # (candidates) -> str
    apply_gemini_prompt_budget = None   # (system_prompt, gemini_contents) -> (str, list)
    get_asset_path = None               # (relative_path) -> str

    # ── Shared mutable refs for stream concurrency ────────────────────
    active_stream_lock = None     # threading.Lock
    active_streams = None         # dict: stream_key -> started_at_iso

    # ── Tkinter availability (for project switch) ─────────────────────
    tkinter_available: bool = False

    # ── Phone mode: the toolbar switch and its second listener ────────
    phone_mode = None   # server.phonemode.PhoneMode

    # ── Overtime V2 runtime ───────────────────────────────────────────
    overtime_runtime = None   # server.engine.overtime.runtime.OvertimeRuntime

    # ── Class/module references ──────────────────────────────────────
    patch_engine = None   # server.patch_engine.PatchEngine class ref

    # ── Config helpers ────────────────────────────────────────────────
    load_relay_config = None  # _load_relay_config() -> dict

    # ── Locks & mutable collections (shared references) ──────────────
    file_lock_manager = None


# Module-level singleton — import this in route modules.
state = ServerState()


def initialize_shared_state(**kwargs):
    """Populate the shared state singleton from server.py globals.

    Called once at server startup, after all globals are ready.
    Accepts keyword arguments matching ``ServerState`` field names.
    """
    for key, value in kwargs.items():
        if not hasattr(state, key):
            raise AttributeError(
                f"ServerState has no field '{key}' — check for typos"
            )
        setattr(state, key, value)
