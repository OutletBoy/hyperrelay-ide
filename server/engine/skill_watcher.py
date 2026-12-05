"""
Feature A (Gap 11): Live File Watcher — Hot-Reload Skills

Watches .pinpals/skills/ (and optional extra dirs) for changes.
On change: bumps version counter, calls on_change callback, which
invalidates the skill snapshot cache and emits SSE event.

Uses watchdog library with 250ms debounce to prevent rapid-fire reloads
during multi-file saves.

Invariants:
- A-INV-5: Watcher failure never crashes the server. Falls back to manual reload.
- A-INV-6: Debounce prevents rapid-fire reloads during multi-file saves.
"""

import threading
import time
from pathlib import Path
from typing import Callable, List, Optional


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

DEBOUNCE_MS = 250
WATCHED_EXTENSIONS = frozenset({".md", ".py", ".sh", ".js", ".json", ".yaml", ".yml"})
IGNORED_DIRS = frozenset({".git", "__pycache__", "node_modules", ".quarantine"})


# ════════════════════════════════════════════════════════════════
# SKILL FILE WATCHER
# ════════════════════════════════════════════════════════════════

class SkillFileWatcher:
    """Watches skill directories for file changes with debounced reload.

    Usage:
        watcher = SkillFileWatcher(
            skill_dirs=[Path(".pinpals/skills")],
            on_change=lambda version: print(f"Skills changed, v{version}")
        )
        watcher.start()
        # ... later ...
        watcher.stop()
    """

    def __init__(
        self,
        skill_dirs: List[Path],
        on_change: Callable[[int], None],
        debounce_ms: int = DEBOUNCE_MS,
    ):
        self._skill_dirs = skill_dirs
        self._on_change = on_change
        self._debounce_ms = debounce_ms
        self._version = 0
        self._debounce_timer: Optional[threading.Timer] = None
        self._lock = threading.Lock()
        self._observer = None
        self._started = False

    @property
    def version(self) -> int:
        """Current watcher version. Bumped on every debounced change event."""
        return self._version

    def start(self) -> bool:
        """Start watching skill directories.

        Returns True if started successfully, False on error.
        A-INV-5: Never raises. Returns False on any error.
        """
        if self._started:
            return True

        try:
            from watchdog.observers import Observer
            from watchdog.events import FileSystemEventHandler

            class _Handler(FileSystemEventHandler):
                def __init__(self, watcher_ref):
                    super().__init__()
                    self._watcher = watcher_ref

                def on_any_event(self, event):
                    # Filter by extension
                    src = getattr(event, 'src_path', '') or ''
                    if src:
                        ext = Path(src).suffix.lower()
                        name = Path(src).name
                        # Skip ignored dirs
                        for part in Path(src).parts:
                            if part in IGNORED_DIRS:
                                return
                        # Skip non-watched extensions (but allow directory events)
                        if ext and ext not in WATCHED_EXTENSIONS:
                            return
                        # Skip hidden files
                        if name.startswith('.') and name != '.origin.json':
                            return

                    self._watcher._debounced_reload()

            self._observer = Observer()
            handler = _Handler(self)

            dirs_watched = 0
            for d in self._skill_dirs:
                if d.exists() and d.is_dir():
                    self._observer.schedule(handler, str(d), recursive=True)
                    dirs_watched += 1

            if dirs_watched == 0:
                print("⚠️ [Skill Watcher] No valid skill directories to watch")
                return False

            self._observer.daemon = True
            self._observer.start()
            self._started = True
            print(f"👁️ [Skill Watcher] Watching {dirs_watched} director{'y' if dirs_watched == 1 else 'ies'} (debounce: {self._debounce_ms}ms)")
            return True

        except ImportError:
            print("⚠️ [Skill Watcher] watchdog not installed. Hot-reload disabled. Install with: pip install watchdog")
            return False
        except Exception as e:
            print(f"⚠️ [Skill Watcher] Failed to start: {e}. Hot-reload disabled.")
            return False

    def stop(self) -> None:
        """Stop watching. Safe to call multiple times."""
        if self._observer and self._started:
            try:
                self._observer.stop()
                self._observer.join(timeout=5.0)
            except Exception as e:
                print(f"⚠️ [Skill Watcher] Error stopping: {e}")
            finally:
                self._started = False

        with self._lock:
            if self._debounce_timer:
                self._debounce_timer.cancel()
                self._debounce_timer = None

    def _debounced_reload(self) -> None:
        """Schedule a debounced reload. Multiple rapid calls → single fire."""
        with self._lock:
            if self._debounce_timer:
                self._debounce_timer.cancel()
            self._debounce_timer = threading.Timer(
                self._debounce_ms / 1000.0,
                self._fire_change
            )
            self._debounce_timer.daemon = True
            self._debounce_timer.start()

    def _fire_change(self) -> None:
        """Fire the change event. Bumps version and calls on_change."""
        self._version += 1
        version = self._version
        print(f"🔄 [Skill Watcher] Skills changed (v{version})")
        try:
            self._on_change(version)
        except Exception as e:
            # A-INV-5: Never crash the server
            print(f"⚠️ [Skill Watcher] on_change callback error: {e}")
