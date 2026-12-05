"""HyperRelay -- the IDE's HTTP server.

>>> THE MODULE BODY BUILDS.  ``main()`` STARTS.  <<<

Reading this file must cost a reader nothing.  Until 2026-09-16 it cost them
eight seconds and a directory: loading server.py ran the whole startup --
every engine import, the outbound-stats thread, the skill watcher, MCP
auto-start, the chat-history recovery scan -- and ``USER_DATA_PATH`` was
``os.getcwd()``, evaluated in the module body, so a tool that merely READ
this file created ``relay/`` and ``.pinpals/`` in whatever directory it
happened to be standing in.  Run from the human's own checkout, that was
their own ``relay/``.

So: importing this module now defines things and does nothing else.  Every
side effect -- every heavy import, every thread, every directory, every byte
written, the command line, the console encoding -- lives in
``_build_runtime()``, which ``main()`` calls, which the ``__main__`` guard at
the foot of the file calls.  A reader is not a launcher.

**The names ``_build_runtime()`` creates do not exist until it runs.**
``RELAY_DIR``, ``PORT``, ``PHONE_GATE``, ``session_memory`` and the rest are
listed in its ``global`` statement; that statement is the inventory.  Code
inside a function or a handler method reads them normally, because by the
time anything serves a request the runtime has been built.

Enforced by ``tests/test_serverbody_module_body_builds.py`` and
``tests/test_serverport_import_does_not_start.py``.
"""
import sys
import os
import re
import json
import ssl
import urllib.request
import urllib.parse
import urllib.error
import webbrowser
import subprocess
import threading
import base64  # Phase 35: For decoding image data
import uuid  # Phase 35: For generating unique filenames
from datetime import datetime  # Phase 35: For timestamped filenames
import time
import shutil
import hashlib
import http.server
import socketserver
from collections import defaultdict, deque
# ----------------------------------------------------------------------
# The parts of the IDE that are not the HTTP server (sec-9).
#
# Each of these was module-level code in THIS file until 2026-09-16, when it
# stood at 1582 lines against a 1000-line ceiling. Each is stdlib-only, costs
# a reader nothing to import, and does nothing at all until it is called.
# ----------------------------------------------------------------------
from server import background_services
from server import origin_guard
from server import outbound_stats
from server import workspace
from server.file_context import build_file_context, get_file_tree, is_safe_path
from server.outbound_stats import (get_outbound_stats_snapshot,
                                   record_outbound_request,
                                   save_outbound_stats_to_disk)
from server.user_data import init_json_file, initialize_user_data
from server.workspace import (get_active_project_root, get_project_id,
                              get_workspace_dir, switch_project)


# ================================================================
# PHASE 9: PyInstaller Frozen EXE Support
# ================================================================
def get_asset_path(relative_path):
    """
    Returns the path to internal bundled assets (HTML, server modules).
    - When running as PyInstaller bundle: assets are in sys._MEIPASS (temp folder)
    - When running as script: assets are next to server.py
    """
    if getattr(sys, 'frozen', False):
        # Running as PyInstaller bundle - internal temp folder
        base_path = sys._MEIPASS
    else:
        # Running as script - current directory
        base_path = os.path.dirname(os.path.abspath(__file__))
    
    return os.path.join(base_path, relative_path)

# Asset root for bundled files (index.html, server/, docs/) - READ ONLY in frozen mode
ASSET_ROOT = get_asset_path('')


# Which streams are in flight right now, for the UI's own busy light.
ACTIVE_STREAM_LOCK = threading.Lock()
ACTIVE_STREAMS = {}  # key -> started_at_iso


# Upload limits.  Constants, read by the shared state the runtime builds.
MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5MB
ALLOWED_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}


def _load_relay_config() -> dict:
    """Load relay/config.json and return as dict. Returns empty dict on failure."""
    config_path = os.path.join(RELAY_DIR, 'config.json')
    try:
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                return json.load(f)
    except Exception as e:
        print(f"⚠️ [Config] Failed to load relay config: {e}")
    return {}


# The legacy provider-streaming helpers (T7.2) live in
# server/routes/external_ai_helpers.py, which documents them itself.


# Phase 33.2: Threading Support for Concurrent Connections
class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """
    Allows the server to handle multiple requests concurrently.
    Critical for non-blocking UI - lets users read files while AI streams responses.
    """
    daemon_threads = True  # Force threads to close when main process dies
    # Listen backlog. socketserver's default is 5. A page load opens ~77
    # HTTP/1.0 connections in a burst, and any moment the accept loop is
    # behind (a handler thread holding the GIL on a large JSON reply) the
    # kernel refuses the overflow outright: measured 2026-09-18, 35
    # consecutive ERR_CONNECTION_REFUSED script loads on one page load, so
    # whichever component those scripts owned was silently dead for the
    # tab. 128 lets the kernel hold the burst until the loop catches up.
    request_queue_size = 128

# phoneaccess: the bind host and the exposed-launcher key live in their own
# module (sec-9 -- this file is already past the hard ceiling, so the new
# logic does not land here). PhoneAccessMixin comes FIRST in the bases so
# RelayHandler's own end_headers() reaches it through super().
from server.phoneaccess import (PhoneAccessGate, PhoneAccessMixin,
                               resolve_bind_host, resolve_bind_port)
# httpgate: a request whose body went unread closes its connection, so the
# body can never be parsed as a second request (server/httpgate.py).
from server import httpgate


class RelayHandler(PhoneAccessMixin, httpgate.BodyGuardMixin,
                   http.server.SimpleHTTPRequestHandler):
    # Complementary to the listen backlog (request_queue_size = 128): speak
    # HTTP/1.1 so Chrome can reuse a TCP connection across static scripts
    # instead of a fresh handshake per tag. Content-Length is already set
    # on every static 200. Hardening, not the root-cause fix (85d0ee76).
    protocol_version = "HTTP/1.1"

    def send_response(self, code, message=None):
        """Track response state to prevent double-response in multi-chain do_POST."""
        self._response_started = True
        self._sent_content_length = False
        self._streaming_response = False
        super().send_response(code, message)

    def send_header(self, keyword, value):
        key = (keyword or "").lower()
        if key == "content-length":
            self._sent_content_length = True
        if key == "content-type" and "event-stream" in str(value).lower():
            self._streaming_response = True
        super().send_header(keyword, value)

    def end_headers(self):
        try:
            path = getattr(self, 'path', '') or ''
            parsed = urllib.parse.urlparse(path)
            req_path = (parsed.path or '')

            # Prevent stale UI assets from being served from browser cache.
            if req_path == '/' or req_path.endswith('/index.html') or req_path.endswith('.html'):
                self.send_header('Cache-Control', 'no-store')
            elif req_path.startswith('/js/') or req_path.endswith('.js'):
                self.send_header('Cache-Control', 'no-store')
            elif req_path.startswith('/css/') or req_path.endswith('.css'):
                self.send_header('Cache-Control', 'no-store')
        except Exception:
            pass

        # HTTP/1.1 keep-alive without Content-Length hangs the client
        # (Chrome waits forever for the body). Streaming SSE is the
        # exception; every other reply must length or close.
        if (
            self.protocol_version >= "HTTP/1.1"
            and not getattr(self, "_streaming_response", False)
            and not getattr(self, "_sent_content_length", False)
        ):
            self.send_header("Connection", "close")
            self.close_connection = True

        return super().end_headers()

    def do_GET(self):
        # >>> A GET IS NOT SAFE BY VIRTUE OF BEING A GET. <<<
        #
        # Measured 2026-09-16 over all 118 GET-side handlers: most only read,
        # but `GET /api/claude-code/status` runs `claude --version` as a
        # SUBPROCESS on this machine. The verb does not decide, so the API is
        # guarded on the way in like every other one.
        #
        # THE DOCUMENT IS NOT GUARDED, AND THAT IS THE POINT OF THE PREFIX.
        # Opening the IDE from a link in a chat app, a bookmark bar, or the QR
        # code on the phone is a NAVIGATION: it carries `Sec-Fetch-Site:
        # cross-site` and no `Origin`, and refusing it would refuse the person
        # their own IDE. Nothing served outside /api/ changes state, and with
        # no Allow-Origin header a foreign page cannot read those bytes anyway.
        # The prefix is tested on the PARSED path, the same string the
        # dispatcher routes on; see is_api_request for the shape that walked
        # past the raw test.
        if origin_guard.is_api_request(self) and origin_guard.guard(self):
            return

        # T7.2: All /api/* GET routes dispatched via server/routes/
        from server.routes import dispatch_get
        if dispatch_get(self):
            return

        if self.path.startswith('/relay/attachments/'):
            # Serve attachment files -- only from inside the attachments
            # folder (httpgate: this branch had no containment at all).
            try:
                file_path = httpgate.attachment_file(self.path, ATTACHMENTS_DIR)
                if file_path:
                    # Determine content type
                    ext = os.path.splitext(file_path)[1].lower()
                    content_types = {
                        '.png': 'image/png',
                        '.jpg': 'image/jpeg',
                        '.jpeg': 'image/jpeg',
                        '.gif': 'image/gif',
                        '.webp': 'image/webp'
                    }
                    content_type = content_types.get(ext, 'application/octet-stream')
                    
                    with open(file_path, 'rb') as f:
                        content = f.read()
                    
                    self.send_response(200)
                    self.send_header('Content-type', content_type)
                    self.send_header('Content-Length', len(content))
                    self.end_headers()
                    self.wfile.write(content)
                else:
                    self.send_response(404)
                    self.end_headers()
            except Exception as e:
                print(f"Error serving attachment: {e}")
                self.send_response(500)
                self.end_headers()

        elif self.path.startswith('/project/'):
            # Phase 34.5: Serve project files (images, assets, etc.) for asset browser
            try:
                # Contained by component, links resolved (server/pathguard.py);
                # the string prefix this replaced admitted sibling folders.
                full_path = httpgate.project_path(self.path, get_active_project_root())
                if full_path is None:
                    self.send_response(403)
                    self.send_header('Content-type', 'text/plain')
                    self.end_headers()
                    self.wfile.write(b'Access denied: Path outside project')
                    return
                
                if os.path.exists(full_path) and os.path.isfile(full_path):
                    # Determine content type
                    ext = os.path.splitext(full_path)[1].lower()
                    content_types = {
                        '.png': 'image/png',
                        '.jpg': 'image/jpeg',
                        '.jpeg': 'image/jpeg',
                        '.gif': 'image/gif',
                        '.bmp': 'image/bmp',
                        '.svg': 'image/svg+xml',
                        '.webp': 'image/webp',
                        '.ico': 'image/x-icon'
                    }
                    content_type = content_types.get(ext, 'application/octet-stream')
                    
                    with open(full_path, 'rb') as f:
                        content = f.read()
                    
                    self.send_response(200)
                    self.send_header('Content-type', content_type)
                    self.send_header('Content-Length', len(content))
                    # Avoid stale previews when files are overwritten (common for generated images)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(content)
                else:
                    self.send_response(404)
                    self.send_header('Content-type', 'text/plain')
                    self.end_headers()
                    self.wfile.write(b'File not found')
            except Exception as e:
                print(f"Error serving project file: {e}")
                self.send_response(500)
                self.send_header('Content-type', 'text/plain')
                self.end_headers()
                self.wfile.write(f'Error: {str(e)}'.encode('utf-8'))

        else:
            # Default to serving static files: bundled assets from ASSET_ROOT
            # (PyInstaller support) first, then the active project. Never
            # relay/ (the saved keys), never outside either folder (httpgate).
            status, request_path, file_to_serve = httpgate.static_file(
                self.path, (ASSET_ROOT, get_active_project_root()))
            if status == 403:
                httpgate.refuse_and_close(self, 403, httpgate.NOT_SERVED)
                return
            if status == 404:
                self.send_response(404)
                self.send_header('Content-type', 'text/html')
                self.end_headers()
                self.wfile.write(httpgate.not_found_page(request_path))
                return
            
            # Serve the file
            try:
                # Determine content type
                ext = os.path.splitext(file_to_serve)[1].lower()
                content_types = {
                    '.html': 'text/html',
                    '.js': 'application/javascript',
                    '.css': 'text/css',
                    '.json': 'application/json',
                    '.png': 'image/png',
                    '.jpg': 'image/jpeg',
                    '.jpeg': 'image/jpeg',
                    '.gif': 'image/gif',
                    '.webp': 'image/webp',
                    '.ico': 'image/x-icon',
                    '.svg': 'image/svg+xml',
                    '.woff': 'font/woff',
                    '.woff2': 'font/woff2',
                    '.ttf': 'font/ttf',
                }
                content_type = content_types.get(ext, 'application/octet-stream')
                
                # Read and serve file
                mode = 'rb' if ext in ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.woff', '.woff2', '.ttf'] else 'r'
                
                # Use lock to prevent reading while writing
                with FileLockManager.lock(file_to_serve):
                    with open(file_to_serve, mode, encoding=None if mode == 'rb' else 'utf-8') as f:
                        content = f.read()
                
                if isinstance(content, str):
                    content = content.encode('utf-8')
                
                self.send_response(200)
                self.send_header('Content-type', content_type)
                self.send_header('Content-Length', len(content))
                # Prevent stale UI assets (index.html/JS/CSS) after code changes
                if ext in ['.html', '.js', '.css']:
                    self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(content)
            except Exception as e:
                print(f"Error serving file {file_to_serve}: {e}")
                self.send_response(500)
                self.end_headers()

    def do_POST(self):
        # >>> THE WRITE SIDE. EVERY POST, BEFORE ANYTHING READS THE BODY. <<<
        #
        # A cross-origin POST that qualifies as a CORS simple request is sent
        # with NO preflight, so dropping Access-Control-Allow-Origin stops a
        # foreign page READING the reply and does nothing at all about the
        # request EXECUTING. This is the half that stops it: before the body is
        # read, before any route is chosen, and before the fall-through chain
        # below -- which is where `/api/terminal` and `/api/server/restart`
        # live. See server/origin_guard.py for what counts as this server.
        if origin_guard.guard(self):
            return

        # Sticky Shell: the terminal's cwd lives in the shared state and is
        # written by server/routes/terminal.py, not here.
        import traceback
        self._response_started = False  # Reset per-request; guards multi-chain fall-through
        
        # DEBUG: Log all POST requests to trace 404 issue
        print(f"🔍 [DEBUG POST] Path: {self.path}")

        # T7.2: All /api/* POST routes dispatched via server/routes/
        from server.routes import dispatch_post
        if dispatch_post(self):
            return

        if self._response_started:
            return

        # oneengine-a: the relay trigger (/api/relay/trigger/stream) ran the old
        # engine's route handler here. It is refused in server/routes/one_engine.py,
        # registered in dispatch_post above, so nothing reaches this point for it.
        self.send_response(404)
        self.end_headers()

    def do_DELETE(self):
        # State-changing by definition; guarded like POST.
        if origin_guard.guard(self):
            return

        from server.routes import dispatch_delete
        if dispatch_delete(self):
            return

        if not self._response_started:
            self.send_response(404)
            self.end_headers()

    def do_OPTIONS(self):
        """Answer what this server allows -- and grant no origin anything.

        >>> THIS USED TO SAY YES TO EVERY WEBSITE, FOR EVERY PATH. <<<
        It replied 200 with `Access-Control-Allow-Origin: *`,
        `Allow-Methods: GET, POST, DELETE, OPTIONS` and
        `Allow-Headers: Content-Type` regardless of what was asked for, so a
        foreign page's preflight always succeeded and it was not even confined
        to the request shapes that need no preflight.

        A preflight is only ever sent cross-origin -- a same-origin request
        never makes one -- so the IDE's own page never reaches this. `Allow`
        is the plain HTTP method list and grants nobody a read.
        """
        if origin_guard.guard(self):
            return

        self.send_response(200)
        self.send_header('Allow', 'GET, POST, DELETE, OPTIONS')
        self.end_headers()


# ================================================================
# THE STARTUP, STEP BY STEP. Each of these was a stretch of the module
# body until 2026-09-16; _build_runtime() below calls them in this order.
# ================================================================

def _make_user_data():
    """Choose where this run's writable data lives, and provision it.

    ``os.getcwd()`` is read HERE -- when a person started the IDE -- and
    not at import, which is what used to make a tool that merely READ
    server.py create a relay/ folder wherever it happened to stand."""
    global USER_DATA_PATH

    # User data path for writable files (relay/, config, chats) - ALWAYS WRITABLE
    USER_DATA_PATH = os.getcwd()

    print(f"📦 [Dist] Asset root: {ASSET_ROOT}")
    print(f"📂 [Dist] User data path: {USER_DATA_PATH}")

    # First-run provisioning. The directory is an ARGUMENT now, so a
    # reader of this line can see where the folders land.
    initialize_user_data(USER_DATA_PATH)

    # The request counters, and the mark for when this run started -- so
    # the rate the UI shows is measured from when the PERSON started.
    outbound_stats.begin(
        os.path.join(USER_DATA_PATH, 'relay', 'outbound_stats.json'))
    # droppath D4: chat copies no chat names are removed after 30 days, on
    # the stats timer that is already running (no thread of its own).
    from server import chat_attachment_cleanup
    outbound_stats.add_periodic(chat_attachment_cleanup.sweep_if_due)


def _import_engines():
    """Load the engines and say which of the optional ones are here.

    This is where the seconds go: several of these pull in provider SDKs.
    A reader of server.py pays none of it.  Every name is declared global
    because the steps below and the request handlers read them off this
    module, exactly as they did when this was the module body."""
    global RAG_AVAILABLE, get_rag_engine, shutdown_rag_engine, MEMORY_AVAILABLE
    global session_memory, SessionMemory, get_session_memory, PatchEngine
    global get_search_engine, reload_search_engine, get_checkpoint_manager, SummarizationManager
    global apply_state_patch, set_active_agent_state, set_relay_state, AgentManager
    global get_agent_manager, ServerToolEngine
    global initialize_image_engine, get_image_engine, is_image_available
    global update_image_engine_root, AgentRouteHandler, FeatureFlags, create_route_handler
    global get_feature_flags, AGENTIC_CORE_AVAILABLE, TKINTER_AVAILABLE, tk
    global filedialog

    # Phase 14: Multi-Project Workspace Support - GUI imports
    try:
        import tkinter as tk
        from tkinter import filedialog
        TKINTER_AVAILABLE = True
    except ImportError:
        TKINTER_AVAILABLE = False
        print("⚠️ [Workspace] tkinter not available - project switching disabled")

    print("=" * 60)
    print("🚀 HYPERRELAY SERVER STARTING - VERSION 2025-11-28-V2")
    print("=" * 60)

    # Deep Context RAG Engine
    try:
        from rag_engine import get_rag_engine, shutdown_rag_engine
        RAG_AVAILABLE = True
    except ImportError as e:
        print(f"⚠️ RAG Engine not available: {e}")
        RAG_AVAILABLE = False
        get_rag_engine = None
        shutdown_rag_engine = None

    # Episodic Memory System ("Short-Term Brain")
    # CRITICAL: This MUST initialize. No silent failures - crash if broken.
    # Ensure the project root is in the path for module imports
    _project_root = os.path.dirname(os.path.abspath(__file__))
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)

    from server.session_memory import SessionMemory, get_session_memory
    from server.patch_engine import PatchEngine
    from server.web_engine import get_search_engine, reload_search_engine
    from server.checkpoint_engine import get_checkpoint_manager
    from server.engine.checkpoint_manager import CheckpointManager as SummarizationManager
    from server.engine.control_plane import apply_state_patch, set_active_agent_state, set_relay_state
    from server.agent_manager import AgentManager, get_agent_manager
    from server.tool_engine import ServerToolEngine
    session_memory = get_session_memory()
    MEMORY_AVAILABLE = True
    print(f"🧠 [Memory] Episodic Memory System initialized: {session_memory}")
    print(f"🔧 [Patch] Atomic Diff Engine loaded")
    print(f"🌐 [Web] Search Engine loaded (Tavily)")
    print(f"⏱️ [Time] Checkpoint Engine loaded (Time Travel)")
    print(f"🎭 [Agents] Multi-Agent Roster loaded (Phase 7)")

    # Phase 38: the Music Engine is NOT imported here (fastboot, 2026-09-22):
    # it costs ~0.9 s of google.genai and no first page uses it. The
    # background services load it after the listen, only when a Google key
    # is there to initialise it with; its routes import it on first use.

    # Phase 34: Image Engine (Imagen 3)
    from server.image_engine import initialize_image_engine, get_image_engine, is_image_available, update_image_engine_root
    print(f"🎨 [Image] Image Engine loaded (Google Imagen 3)")

    # Phase 8: Agentic Core (Windsurf-style Agent Loop)
    try:
        from server.engine.routes import AgentRouteHandler, FeatureFlags, create_route_handler, get_feature_flags
        AGENTIC_CORE_AVAILABLE = True
        print(f"🤖 [Agent] Agentic Core loaded (Phase 0-9)")
    except ImportError as e:
        print(f"⚠️ [Agent] Agentic Core not available: {e}")
        AGENTIC_CORE_AVAILABLE = False


def _make_data_paths():
    """Name every writable path, make the folders, migrate the old chat file."""
    global RELAY_DIR, CHATS_DIR, ATTACHMENTS_DIR, SNAPSHOTS_DIR
    global OLD_HISTORY_FILE, WINDSURF_QUEUE, ANTIGRAVITY_QUEUE, DEFAULT_CHAT_FILE

    # PHASE 9: Use USER_DATA_PATH for all writable relay files
    RELAY_DIR = os.path.join(USER_DATA_PATH, 'relay')
    CHATS_DIR = os.path.join(RELAY_DIR, 'chats')
    ATTACHMENTS_DIR = os.path.join(RELAY_DIR, 'attachments')
    SNAPSHOTS_DIR = os.path.join(RELAY_DIR, 'snapshots')
    OLD_HISTORY_FILE = os.path.join(RELAY_DIR, 'chat_history.json')
    WINDSURF_QUEUE = os.path.join(RELAY_DIR, 'windsurf_queue.json')
    ANTIGRAVITY_QUEUE = os.path.join(RELAY_DIR, 'antigravity_queue.json')

    # Directories already created by initialize_user_data(), but ensure they exist
    for d in [RELAY_DIR, CHATS_DIR, ATTACHMENTS_DIR, SNAPSHOTS_DIR]:
        if not os.path.exists(d):
            os.makedirs(d)

    # Migration: Move old chat_history.json to chats/default.json if needed
    DEFAULT_CHAT_FILE = os.path.join(CHATS_DIR, 'default.json')
    if os.path.exists(OLD_HISTORY_FILE) and not os.path.exists(DEFAULT_CHAT_FILE):
        print(f"Migrating {OLD_HISTORY_FILE} to {DEFAULT_CHAT_FILE}...")
        shutil.move(OLD_HISTORY_FILE, DEFAULT_CHAT_FILE)
    elif not os.path.exists(DEFAULT_CHAT_FILE):
        init_json_file(DEFAULT_CHAT_FILE, [])

    init_json_file(WINDSURF_QUEUE, {"commands": []})
    init_json_file(ANTIGRAVITY_QUEUE, {"commands": []})


def _configure_workspace():
    """Hand the workspace engine this run's data and re-open the last project."""
    global PROJECT_ROOT

    # The search engine and the short-term memory are HANDED OVER rather
    # than reached for, so server/workspace.py loads on its own.
    workspace.configure(
        RELAY_DIR,
        rag_engine=get_rag_engine if RAG_AVAILABLE else None,
        session_memory=session_memory if MEMORY_AVAILABLE else None,
    )

    # This also decides whether the IDE comes up on its folder gate.
    workspace.restore_last_project()

    # Backward compatibility alias
    PROJECT_ROOT = get_active_project_root()


def _build_phone_access():
    """Read the command line, and build the two doors a phone can come in by.

    Nothing here BINDS anything: main() does that, once, and tells these
    two what port it really got."""
    global BIND_HOST, PORT, PHONE_KEY_STORE, PHONE_GATE
    global BROWSE_URL, PHONE_MODE

    # NOTE: CHATS_DIR is set by switch_project() to workspace-specific directory
    # Do NOT override it here - that was causing wrong chat list to load

    # THE ONLY PORT AND THE ONLY HOST IN THIS FILE, resolved together, from the
    # command line and from nothing else -- see server/phoneaccess.py.
    #
    # This file used to assign `PORT = 8080` TWICE, once here and once in the
    # config block far above, with a comment explaining which of the two the bind
    # site happened to read. A knob added to the loser would have passed every
    # test anyone would think to write and moved nothing. There is one now, the
    # 8080 lives in phoneaccess beside the default host, and `--port` overrides it.
    #
    # `--port 0` means "any free port": PORT holds the REQUEST until main() binds,
    # and main() replaces it with what the socket actually got before printing it.
    BIND_HOST = resolve_bind_host(sys.argv[1:])
    PORT = resolve_bind_port(sys.argv[1:])
    # phonekey: this PC's key, kept OUTSIDE the repo so it survives a restart and
    # the phone's bookmark keeps working. ONE store, shared by the launcher's gate
    # and by the toolbar switch, so both doors hand out the same key and pressing
    # "Reset key" in the panel changes the one the launcher window is printing.
    # The store is only ASKED on an exposed bind, so a local start still creates no
    # key file at all.
    from server.phonekey import PhoneKeyStore
    PHONE_KEY_STORE = PhoneKeyStore()
    PHONE_GATE = PhoneAccessGate(BIND_HOST, key_store=PHONE_KEY_STORE)
    RelayHandler.phoneaccess_gate = PHONE_GATE
    BROWSE_URL = PHONE_GATE.browse_url(PORT)

    # phonemode: the switch in the IDE's own toolbar. OFF is the default and is
    # exactly the local-only start above; ON opens a SECOND listener on every
    # interface, in this process, with its own armed gate -- see server/phonemode.py.
    #
    # PHONE_GATE is handed over as the launcher_gate, and PhoneMode reads that
    # gate's own ``armed`` rather than anyone's word for it: a start from
    # Start_IDE_For_Phone_EXPOSED.bat is ALREADY on the wifi, so the switch has to
    # report ON and say which window closes it. A loopback start hands over a
    # DISARMED gate, which is not a lock at all, and the switch starts off.
    from server.phonemode import PhoneMode
    PHONE_MODE = PhoneMode(RelayHandler, port=PORT, launcher_gate=PHONE_GATE,
                           key_store=PHONE_KEY_STORE)
    print(f"Monitoring: {WINDSURF_QUEUE} and {ANTIGRAVITY_QUEUE}")
    print(f"Chats Directory: {workspace.get_chats_dir()}")



def _publish_shared_state():
    """Hand the route modules everything they read, and scan for lost writes.

    The route handlers under server/routes/ do not import this module --
    they read one shared state object, and this is where it is filled in."""
    global _shared_state

    # ════════════════════════════════════════════════════════════════
    # T7.2: Populate shared state for route handler modules
    # ════════════════════════════════════════════════════════════════
    from server.routes.shared_state import initialize_shared_state
    from server.routes.shared_state import state as _shared_state
    from server.routes import external_ai_helpers as _ext_helpers
    initialize_shared_state(
        asset_root=ASSET_ROOT,
        user_data_path=USER_DATA_PATH,
        relay_dir=RELAY_DIR,
        chats_dir=workspace.get_chats_dir(),
        attachments_dir=ATTACHMENTS_DIR,
        snapshots_dir=SNAPSHOTS_DIR,
        port=PORT,
        active_project_root=get_active_project_root(),
        active_terminal_cwd=workspace.get_terminal_cwd(),
        session_memory=session_memory,
        rag_available=RAG_AVAILABLE,
        memory_available=MEMORY_AVAILABLE,
        agentic_core_available=AGENTIC_CORE_AVAILABLE,
        get_active_project_root=get_active_project_root,
        get_project_id=get_project_id,
        get_workspace_dir=get_workspace_dir,
        get_agent_manager=get_agent_manager,
        get_rag_engine=get_rag_engine,
        get_checkpoint_manager=get_checkpoint_manager,
        get_search_engine=get_search_engine,
        record_outbound_request=record_outbound_request,
        is_safe_path=is_safe_path,
        patch_engine=PatchEngine,
        file_lock_manager=FileLockManager,
        load_relay_config=_load_relay_config,
        # Phase 5 additions
        project_root=PROJECT_ROOT,
        server_started_at=outbound_stats.SERVER_STARTED_AT,
        max_image_size=MAX_IMAGE_SIZE,
        allowed_extensions=ALLOWED_EXTENSIONS,
        switch_project=switch_project,
        get_outbound_stats_snapshot=get_outbound_stats_snapshot,
        tkinter_available=TKINTER_AVAILABLE,
        # Phase 6 additions
        windsurf_queue=WINDSURF_QUEUE,
        antigravity_queue=ANTIGRAVITY_QUEUE,
        # Phase 7 additions (agents + external_ai)
        create_route_handler=create_route_handler,
        get_feature_flags=get_feature_flags,
        set_active_agent_state=set_active_agent_state,
        build_file_context=build_file_context,
        get_file_tree=get_file_tree,
        extract_gemini_response=_ext_helpers.extract_gemini_response,
        apply_gemini_prompt_budget=_ext_helpers.apply_gemini_prompt_budget,
        active_stream_lock=ACTIVE_STREAM_LOCK,
        active_streams=ACTIVE_STREAMS,
        get_asset_path=get_asset_path,
        # phonemode: the toolbar switch, read by server/routes/phonemode.py
        phone_mode=PHONE_MODE,
    )
    print("🔗 [T7.2] Shared state initialized for route handler modules")
    workspace.propagate_boot_gate()

    # Sprint 12.7 Incremental Persistence: scan chat files at boot for entries
    # that were left with completed=False (server killed mid-stream before the
    # disconnect handler ran).  Runs on a daemon thread so it never blocks the
    # HTTP server from binding its port.
    from pathlib import Path as _Path
    from server.routes.chat_history_writer import _recovery_scan_at_boot as _boot_scan
    threading.Thread(
        target=_boot_scan,
        args=(_Path(RELAY_DIR),),
        daemon=True,
        name="chat-history-recovery-scan",
    ).start()

# ================================================================
# THE RUNTIME -- everything with a side effect, behind the entry point
# ================================================================
def _build_runtime():
    """Build the running IDE: imports, directories, engines, threads, state.

    >>> NOTHING ABOVE THIS FUNCTION DOES ANY OF IT. <<<

    Called once, from ``main()``, which is called once, from the ``__main__``
    guard.  Everything below used to sit at module level, which is why reading
    this file used to start an IDE nobody asked for and cost eight seconds.

    The steps are in the order the module body ran them, and each one says in
    its own ``global`` statement what it adds to this module.  A name declared
    in none of them is a local, and was namespace litter before.
    """
    global FileLockManager

    # The console FIRST, and it belongs to the build rather than to main():
    # this PC's terminal is cp1252 and the startup below speaks in emoji, so a
    # build whose console has not been reconfigured dies partway through on a
    # UnicodeEncodeError.  That is not hypothetical -- it is how the control in
    # tests/test_serverbody_module_body_builds.py failed on 2026-09-16 when
    # this lived in main() instead.
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding='utf-8')

    # The core imports this file's own handler needs. The heavy ones are in
    # _import_engines() below; these are here because they came first in the
    # module body and the order has never been tested any other way.
    from server.core.locks import FileLockManager
    from server.engine.tools import ToolExecutor, ToolCall
    from server.core import ToolCall
    from server.engine.routes import AgentRouteHandler
    from server.engine.checkpoint_manager import CheckpointManager

    _make_user_data()
    _import_engines()
    _make_data_paths()
    _configure_workspace()
    _build_phone_access()
    # The background services (search index, music, skill watcher, MCP
    # auto-start) are NOT started here: main() starts them once the IDE is
    # listening, so none of them delays the first page (fastboot).
    _publish_shared_state()


def main():
    """Start the IDE and serve until it is stopped.

    >>> NOTHING IN THIS FILE STARTS A SERVER UNTIL THIS IS CALLED. <<<

    Until 2026-09-16 the bind and ``serve_forever()`` below sat at MODULE
    level with no ``if __name__ == "__main__":`` guard, so importing this
    module -- which is what any tool reading the routes in-process does --
    started the IDE. ``allow_reuse_address`` is 1, so it did not even fail
    loudly: it took the port off the IDE the person was using, and gave it
    back to nobody when the reader exited. A reader is not a launcher.
    """
    global PORT, BROWSE_URL

    # >>> THE RUNTIME IS BUILT HERE, NOT AT IMPORT. <<<
    #
    # Engines, directories, the command line, the threads. A reader of this
    # file reaches none of it.
    _build_runtime()

    try:
        # Phase 33.2: Use ThreadingHTTPServer for concurrent connections.
        #
        # THE SOCKET IS TAKEN BEFORE ANY OF THIS IS PRINTED. ``--port 0`` asks
        # this PC for any free port, and 0 is a request rather than an address:
        # the real number exists only once the bind has happened. The banner,
        # the phone URL and the browser opened below all read it back off the
        # socket, so nobody is ever handed an address nothing is listening on.
        # With a port named on the command line, that is the same number.
        with ThreadingHTTPServer((BIND_HOST, PORT), RelayHandler) as httpd:
            PORT = httpd.server_address[1]
            BROWSE_URL = PHONE_GATE.browse_url(PORT)
            # Two consumers were handed the port at import, before it was
            # certain: the route modules build their URLs out of the shared
            # state, and the toolbar's phone switch prints a port at whoever
            # reads it. Both are told what was really bound.
            _shared_state.port = PORT
            PHONE_MODE.adopt_bound_port(PORT)

            # The line that names the port, printed once the port is a FACT.
            # It used to be printed in the module body out of the port the
            # command line ASKED for, which with `--port 0` is the number 0 --
            # an address nothing can ever be listening on.
            print(f"Hyper-Relay Server running on {BIND_HOST}:{PORT}", flush=True)

            # Phase 34: Auto-launch browser on startup
            #
            # THE COPY TRAP (2026-09-15): this runs AFTER the banner has
            # finished, so whatever it prints is the LAST address in the window
            # -- and BROWSE_URL is the loopback one. The LA copied it into their
            # phone and got a refused connection. The gate owns the speech now
            # (phoneaccess.browser_open_lines): the line says whose browser that
            # address is for, and on an exposed start the phone URL is reprinted
            # under it so the LAST address on screen is the one that works. A
            # local start prints exactly the one line it always did.
            #
            # The lines are printed here, on this thread, so they land in
            # order; the browser itself is started on its own thread, because
            # how long Windows takes to launch it is the browser's business and
            # the first page must not wait on it (fastboot).
            def open_browser():
                for _line in PHONE_GATE.browser_open_lines(PORT):
                    print(_line, flush=True)
                threading.Thread(target=lambda: webbrowser.open(BROWSE_URL),
                                 daemon=True, name="open-browser").start()

            for _banner_line in PHONE_GATE.banner_lines(PORT):
                print(_banner_line, flush=True)
            PHONE_GATE.start_reminder(port=PORT)

            # The browser opens NOW, with no guessed delay (fastboot): the
            # socket above is already listening, so the page request waits in
            # its queue and is served the moment serve_forever() runs -- it is
            # never refused. Nothing here waits on the browser.
            open_browser()

            # Listen first, warm up after: every background service starts
            # on its own thread while the first page is already being served.
            background_services.start_after_listen(
                RELAY_DIR, PROJECT_ROOT, get_active_project_root(),
                # The skills ship BESIDE this file, at the repo root.
                os.path.join(os.path.dirname(os.path.abspath(__file__)), 'skills'),
                rag_engine=get_rag_engine if RAG_AVAILABLE else None,
                agent_manager=get_agent_manager,
                persona_move=True,   # persona b1: the move of today's files, on first run
            )

            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n🛑 Shutting down server...")
        from server.engine_rebuild import bg_tasks  # TODO: EXTRACT (sec-9: server.py is past 700)
        bg_tasks.shutdown_all()                     # toolsfirst S3: every background task ends
        save_outbound_stats_to_disk(force=True)
        if RAG_AVAILABLE and shutdown_rag_engine:
            shutdown_rag_engine()
        # T1.6: Close httpx provider client pool
        try:
            import asyncio
            from server.engine.providers.http_utils import close_provider_http_clients
            asyncio.run(close_provider_http_clients(all_loops=True))
            print("[T1.6] httpx provider clients closed.")
        except Exception:
            pass
        print("👋 Server stopped.")


if __name__ == "__main__":
    main()
