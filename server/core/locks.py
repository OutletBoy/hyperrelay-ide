"""
File Locking Mechanism
======================
Provides thread-safe file locking to prevent race conditions during concurrent
access to critical files like chat history and configuration.

Uses `threading.RLock` keyed by normalized absolute file path.
"""

import os
import threading
from contextlib import contextmanager
from typing import Dict, Optional

class FileLockManager:
    """
    Manages named locks for file paths to ensure thread safety.
    Singleton-like usage is recommended (all components share one instance or 
    use the global instance).
    """
    _locks: Dict[str, threading.RLock] = {}
    _global_lock = threading.Lock()  # Protects the _locks dict itself

    @classmethod
    def get_lock(cls, file_path: str) -> threading.RLock:
        """
        Get or create a re-entrant lock for the specified file path.
        """
        abs_path = os.path.abspath(file_path).lower() # Normalize path
        
        with cls._global_lock:
            if abs_path not in cls._locks:
                cls._locks[abs_path] = threading.RLock()
            return cls._locks[abs_path]

    @classmethod
    @contextmanager
    def lock(cls, file_path: str):
        """
        Context manager to acquire a lock for a file path.
        
        Usage:
            with FileLockManager.lock("path/to/file.json"):
                # Critical section
                with open(...) as f: ...
        """
        lock = cls.get_lock(file_path)
        lock.acquire()
        try:
            yield
        finally:
            lock.release()
