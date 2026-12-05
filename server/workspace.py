"""Which project the IDE has open, and where that project's data lives.

Every project the person opens gets a UUID, written into a ``.hyperrelay``
marker in the project folder, and an isolated workspace under
``relay/workspaces/<uuid>/`` holding that project's chats and its search
index.  Switching projects re-points the chat store, the search engine and
the short-term memory together, so one project's conversation never shows up
in another's.

Lifted out of ``server.py`` on 2026-09-16 (serverbody): that file was 1582
lines against a 1000-line ceiling, and which-folder-am-I-in is not the HTTP
server's job.  The logic is unchanged.  What changed is that the three things
it used to reach up into ``server.py`` for are now handed to it:

    from server import workspace
    workspace.configure(relay_dir, rag_engine=get_rag_engine,
                        session_memory=session_memory)
    workspace.restore_last_project()

>>> THIS MODULE IS THE ONE THAT HOLDS THE STATE, and it holds it as module
    globals exactly as ``server.py`` did -- ``ACTIVE_PROJECT_ROOT``,
    ``CHATS_DIR``, ``NEEDS_PROJECT``, ``active_terminal_cwd``.  Read them
    through the accessors below rather than importing the values, because
    ``switch_project()`` rebinds them and an imported copy goes stale the
    moment the person opens a different folder. <<<

Importing this module does nothing.  ``configure()`` is what touches the
world, and until it runs ``ACTIVE_PROJECT_ROOT`` is ``None``.
"""
import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime

#: Handed in by ``configure()``.  ``relay/`` for the run that is happening.
RELAY_DIR = None

#: The project the IDE is looking at, and the folder its chats are in.
#: ``switch_project()`` rebinds both.
ACTIVE_PROJECT_ROOT = None
CHATS_DIR = None

#: The terminal's working directory, which follows the project.
active_terminal_cwd = None

#: True when there is no usable project, which makes the IDE block on a
#: "choose a folder" gate rather than pretend it is looking at something.
NEEDS_PROJECT = False

#: Optional collaborators, handed in rather than imported, so this module
#: stays cheap to load and testable without them.  ``_get_rag_engine`` is a
#: callable returning the search engine; ``_session_memory`` is the
#: short-term memory object.  Either may be None, and both are None in a
#: test that only cares about folders.
_get_rag_engine = None
_session_memory = None


def configure(relay_dir, project_root=None, rag_engine=None, session_memory=None):
    """Point the workspace engine at this run's data, before anything asks.

    ``project_root`` defaults to the directory the IDE was started in -- and
    it is read HERE, when a person started it, rather than at import time,
    which is what used to make merely reading ``server.py`` claim a project.
    """
    global RELAY_DIR, CHATS_DIR, ACTIVE_PROJECT_ROOT, active_terminal_cwd
    global _get_rag_engine, _session_memory
    RELAY_DIR = relay_dir
    CHATS_DIR = os.path.join(relay_dir, 'chats')
    ACTIVE_PROJECT_ROOT = os.path.abspath(project_root or '.')
    active_terminal_cwd = ACTIVE_PROJECT_ROOT
    _get_rag_engine = rag_engine
    _session_memory = session_memory
    from server.engine_rebuild import call_record  # ideaudit-a1: tool-call rows
    call_record.configure(os.path.join(relay_dir, 'records'))


def get_chats_dir():
    """The chat store for the project that is open RIGHT NOW."""
    return CHATS_DIR


def get_terminal_cwd():
    """Where the sticky shell is standing."""
    return active_terminal_cwd


def needs_project():
    """True when the IDE has no project and must ask for one."""
    return NEEDS_PROJECT


def restore_last_project():
    """Re-open whatever the person had open last, or ask for a folder.

    Was the module body of ``server.py``; a function now, because opening
    someone's last project is a thing a launcher does and not a thing a
    reader should suffer.
    """
    global NEEDS_PROJECT
    last_project = load_last_project()

    if last_project and os.path.exists(last_project):
        marker_path = os.path.join(last_project, '.hyperrelay')
        if os.path.isfile(marker_path):
            print(f"[Workspace] Restoring last project: {last_project}")
            switch_project(last_project)
        else:
            print(f"[Workspace] Last project has no .hyperrelay marker: {last_project}")
            print(f"[Workspace] Creating marker for existing project...")
            switch_project(last_project)
    else:
        NEEDS_PROJECT = True
        print(f"[Workspace] No valid project configured. IDE will block until project selected.")

# ================================================================
# PHASE 14: MULTI-PROJECT WORKSPACE ENGINE
# ================================================================


def get_project_id(path):
    """Read or create a .hyperrelay marker file containing a UUID project ID.

    Falls back to MD5(path) if the marker cannot be written (read-only dir,
    network mount, permission error). Fallback workspaces are functional but
    not portable -- moving the folder orphans the workspace data.
    """
    abs_path = os.path.abspath(path)
    marker_path = os.path.join(abs_path, '.hyperrelay')

    # Read existing marker
    if os.path.isfile(marker_path):
        try:
            with open(marker_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data['id']
        except (json.JSONDecodeError, KeyError, OSError) as exc:
            print(f"[Workspace] Corrupt .hyperrelay at {marker_path}: {exc}")

    # Create new marker
    new_id = str(uuid.uuid4())
    try:
        os.makedirs(abs_path, exist_ok=True)
        with open(marker_path, 'w', encoding='utf-8') as f:
            json.dump({
                'id': new_id,
                'created': datetime.now(tz=__import__('datetime').timezone.utc).isoformat(),
                'name': os.path.basename(abs_path),
            }, f, indent=2)
        _append_to_gitignore(abs_path, '.hyperrelay')
        print(f"[Workspace] Created .hyperrelay marker: {new_id}")
        return new_id
    except OSError as exc:
        fallback = hashlib.md5(abs_path.encode('utf-8')).hexdigest()
        print(f"[Workspace] Cannot write .hyperrelay to {abs_path}: {exc}")
        print(f"[Workspace] Falling back to MD5 identity: {fallback}")
        return fallback


def _append_to_gitignore(project_root, entry):
    """Append entry to .gitignore if the file exists and entry is not present."""
    gitignore_path = os.path.join(project_root, '.gitignore')
    if not os.path.isfile(gitignore_path):
        return
    try:
        content = open(gitignore_path, 'r', encoding='utf-8').read()
        if entry in content.split('\n'):
            return
        with open(gitignore_path, 'a', encoding='utf-8') as f:
            if not content.endswith('\n'):
                f.write('\n')
            f.write(entry + '\n')
        print(f"[Workspace] Appended '{entry}' to .gitignore")
    except OSError:
        pass

def get_workspace_dir(project_id):
    """
    Get isolated workspace directory for a project.
    Returns: relay/workspaces/{project_id}/
    Creates directory if it doesn't exist.
    """
    workspace_dir = os.path.join(RELAY_DIR, 'workspaces', project_id)
    if not os.path.exists(workspace_dir):
        os.makedirs(workspace_dir)
        # Create subdirectories
        os.makedirs(os.path.join(workspace_dir, 'chats'), exist_ok=True)
        print(f"📁 [Workspace] Created isolated workspace: {workspace_dir}")
    return workspace_dir

def get_active_project_root():
    """Getter for ACTIVE_PROJECT_ROOT to enable dynamic updates."""
    global ACTIVE_PROJECT_ROOT
    return ACTIVE_PROJECT_ROOT

def save_last_project(project_path):
    """Save last opened project with UUID and maintain recent list."""
    last_opened_path = os.path.join(RELAY_DIR, 'last_opened.json')
    project_id = get_project_id(project_path)
    entry = {
        'path': os.path.abspath(project_path),
        'uuid': project_id,
        'name': os.path.basename(os.path.abspath(project_path)),
    }

    existing = {'recent_projects': []}
    if os.path.isfile(last_opened_path):
        try:
            with open(last_opened_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
                if not isinstance(existing.get('recent_projects'), list):
                    existing['recent_projects'] = []
        except (json.JSONDecodeError, OSError):
            pass

    recent = [e for e in existing.get('recent_projects', []) if e.get('uuid') != project_id]
    recent.insert(0, entry)
    recent = recent[:10]

    data = {
        'last_project': entry,
        'recent_projects': recent,
    }
    try:
        with open(last_opened_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except OSError as e:
        print(f"[Workspace] Failed to save last project: {e}")


def load_last_project():
    """Load last opened project path if exists."""
    last_opened_path = os.path.join(RELAY_DIR, 'last_opened.json')
    if os.path.isfile(last_opened_path):
        try:
            with open(last_opened_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                lp = data.get('last_project')
                if isinstance(lp, dict):
                    return lp.get('path')
                if isinstance(lp, str):
                    return lp
        except (json.JSONDecodeError, OSError):
            pass
    return None

def switch_project(new_path):
    """
    Switch active project root and update all global components.
    Returns: (success: bool, message: str)
    """
    global ACTIVE_PROJECT_ROOT, active_terminal_cwd, CHATS_DIR, NEEDS_PROJECT

    if not os.path.exists(new_path) or not os.path.isdir(new_path):
        return False, f"Invalid path: {new_path}"

    old_path = ACTIVE_PROJECT_ROOT
    ACTIVE_PROJECT_ROOT = os.path.abspath(new_path)
    active_terminal_cwd = ACTIVE_PROJECT_ROOT
    NEEDS_PROJECT = False
    
    # Get project ID and workspace directory
    project_id = get_project_id(ACTIVE_PROJECT_ROOT)

    # Migration: if an old MD5-based workspace exists, rename it to the UUID.
    # KNOWN LIMITATION (B5, 2026-06-08 audit daab07d): this legacy-md5 lookup is NOT
    # case- or symlink-canonical (md5(abspath) without realpath/case-fold). On a
    # case-insensitive FS (Windows) or a symlinked root, a legacy workspace created
    # under a different path spelling is missed -> not migrated (orphaned on disk, not
    # deleted; recoverable). Deferred per LA 2026-06-08: current orphans are throwaway
    # test data and new projects use the marker UUID, never the md5 path. Real fix if
    # ever needed: try candidate spellings {abspath, realpath, case-folded x2} and MERGE
    # every match via _merge_directory_trees (a dir opened under multiple spellings has
    # multiple md5 workspaces -> consolidate, not move-only-the-first).
    old_md5_id = hashlib.md5(os.path.abspath(new_path).encode('utf-8')).hexdigest()
    if old_md5_id != project_id:
        old_workspace = os.path.join(RELAY_DIR, 'workspaces', old_md5_id)
        new_workspace = os.path.join(RELAY_DIR, 'workspaces', project_id)
        if os.path.isdir(old_workspace) and not os.path.isdir(new_workspace):
            try:
                shutil.move(old_workspace, new_workspace)
                print(f"[Migration] Migrated workspace from MD5 {old_md5_id} to UUID {project_id}")
            except OSError as exc:
                print(f"[Migration] Failed to migrate workspace: {exc}")

    workspace_dir = get_workspace_dir(project_id)

    print(f"[Workspace] Switching project:")
    print(f"   From: {old_path}")
    print(f"   To:   {ACTIVE_PROJECT_ROOT}")
    print(f"   ID:   {project_id}")
    print(f"   Workspace: {workspace_dir}")
    
    # CRITICAL: Update CHATS_DIR to workspace-specific directory for isolation
    CHATS_DIR = os.path.join(workspace_dir, 'chats')
    if not os.path.exists(CHATS_DIR):
        os.makedirs(CHATS_DIR)
        print(f"📁 [Workspace] Created isolated chat store: {CHATS_DIR}")
    else:
        print(f"💬 [Workspace] Using existing chat store: {CHATS_DIR}")
    
    # Update the search engine if this run has one
    if _get_rag_engine:
        try:
            rag = _get_rag_engine()
            vectors_path = os.path.join(workspace_dir, 'vectors.json')
            rag.set_root(ACTIVE_PROJECT_ROOT, vectors_path)
            print(f"🧠 [RAG] Updated to new project root")
        except Exception as e:
            print(f"⚠️ [RAG] Failed to update: {e}")
    
    # Clear session memory for clean slate
    if _session_memory:
        try:
            _session_memory.clear()
            print(f"🧹 [Memory] Cleared for clean slate")
        except Exception as e:
            print(f"⚠️ [Memory] Failed to clear: {e}")
    
    # BUG FIX: Sync the shared_state singleton so route handlers see the new paths.
    # state.chats_dir was stale after switch, causing /api/chats to return old project's chats.
    try:
        from server.routes.shared_state import state as _state
        _state.chats_dir = CHATS_DIR
        _state.active_project_root = ACTIVE_PROJECT_ROOT
        _state.active_terminal_cwd = active_terminal_cwd
        _state.needs_project = NEEDS_PROJECT
        _state.project_uuid = get_project_id(ACTIVE_PROJECT_ROOT)
    except Exception:
        pass  # First call during startup (before shared_state is populated) -- safe to skip
    
    # Save as last opened project
    save_last_project(ACTIVE_PROJECT_ROOT)
    
    return True, f"Switched to: {ACTIVE_PROJECT_ROOT}"




def propagate_boot_gate():
    """Propagate boot gate to shared_state after initialize_shared_state."""
    try:
        from server.routes.shared_state import state as _state
        _state.needs_project = NEEDS_PROJECT
        if not NEEDS_PROJECT:
            _state.project_uuid = get_project_id(ACTIVE_PROJECT_ROOT)
    except Exception:
        pass
