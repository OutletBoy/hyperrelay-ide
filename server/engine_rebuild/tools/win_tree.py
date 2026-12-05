"""win_tree.py -- pause a Windows process tree before it is ended.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-a-stop-ends-all-server-work.md
("stopall-d fix round 2").
Guide: docs/Master-Project-Guide/rebuild/backend/turn-cancel.md ("Tools").

Why: Stop ends a running command's tree with ``taskkill /T /F``, which ends
one process at a time, children first. Between the child's end and the
root's, a shell goes on: ``cmd1; cmd2`` runs ``cmd2`` -- even starts a process
the kill already listed past. On a busy machine that gap is long enough every
time.

What: ``freeze(root_pid)`` pauses the root, then every process under it, top
down, listing again until no new one appears (each is paused before its own
children are listed, so none can start another unseen). A process counts as
under its parent only if it started after that parent -- a pid Windows reused
for something else is never touched. ``end_frozen`` then ends whatever the
tree kill missed and resumes anything it could not end, so nothing is ever
left paused. Only the command's own tree is touched. Off Windows, or when the
calls are unavailable, ``freeze`` pauses nothing and the tree kill runs as before.
"""
from __future__ import annotations

import functools
from typing import Any

__all__ = ["end_frozen", "freeze", "start_time"]

_TERMINATE, _SUSPEND_RESUME, _QUERY_LIMITED, _SYNCHRONIZE = 0x0001, 0x0800, 0x1000, 0x00100000
_SNAP_PROCESSES = 0x00000002
_WAIT_TIMEOUT = 0x102
#: Listings after the root is paused: each round pauses one more generation.
_ROUNDS = 16


@functools.lru_cache(maxsize=1)
def _api() -> Any:
    """The Win32 calls, typed for 64-bit handles. Raises off Windows."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    handle, dword = wintypes.HANDLE, wintypes.DWORD

    class Entry(ctypes.Structure):              # PROCESSENTRY32W
        _fields_ = [("dwSize", dword), ("cntUsage", dword), ("th32ProcessID", dword),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", dword),
                    ("cntThreads", dword), ("th32ParentProcessID", dword),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", dword),
                    ("szExeFile", ctypes.c_wchar * 260)]

    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = (dword, wintypes.BOOL, dword), handle
    kernel.CreateToolhelp32Snapshot.argtypes = (dword, dword)
    kernel.CreateToolhelp32Snapshot.restype = handle
    for name in ("Process32FirstW", "Process32NextW"):
        getattr(kernel, name).argtypes = (handle, ctypes.POINTER(Entry))
        getattr(kernel, name).restype = wintypes.BOOL
    filetime = ctypes.POINTER(ctypes.c_ulonglong)
    kernel.GetProcessTimes.argtypes = (handle, filetime, filetime, filetime, filetime)
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.TerminateProcess.argtypes, kernel.TerminateProcess.restype = (handle, wintypes.UINT), wintypes.BOOL
    kernel.WaitForSingleObject.argtypes, kernel.WaitForSingleObject.restype = (handle, dword), dword
    kernel.CloseHandle.argtypes, kernel.CloseHandle.restype = (handle,), wintypes.BOOL
    for name in ("NtSuspendProcess", "NtResumeProcess"):
        getattr(ntdll, name).argtypes, getattr(ntdll, name).restype = (handle,), ctypes.c_long
    return ctypes, kernel, ntdll, Entry


def _children(api) -> dict:
    """{parent pid: [child pids]} from one process listing ({} if refused)."""
    ctypes, kernel, _nt, entry_type = api
    snap = kernel.CreateToolhelp32Snapshot(_SNAP_PROCESSES, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return {}
    found: dict = {}
    try:
        entry = entry_type()
        entry.dwSize = ctypes.sizeof(entry_type)
        more = kernel.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            found.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
            more = kernel.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snap)
    return found


def _started(api, handle) -> Any:
    ctypes, kernel, _nt, _e = api
    created, other = ctypes.c_ulonglong(), ctypes.c_ulonglong()
    ok = kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(other),
                                ctypes.byref(other), ctypes.byref(other))
    return created.value if ok else None


def start_time(pid: int) -> Any:
    """When the RUNNING process *pid* was created, or None when it has ended,
    cannot be opened, or off Windows (bgrun: a kill by pid matches it)."""
    try:
        api = _api()
    except (OSError, AttributeError, ImportError, ValueError):
        return None
    _ct, kernel, _nt, _e = api
    handle = kernel.OpenProcess(_QUERY_LIMITED | _SYNCHRONIZE, False, pid)
    if not handle:
        return None
    try:
        if kernel.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:     # it has ended
            return None
        return _started(api, handle)
    finally:
        kernel.CloseHandle(handle)


def freeze(root_pid: int) -> list:
    """Pause *root_pid* and every process under it; the open handles of what
    was paused ([] when nothing could be, or off Windows)."""
    try:
        api = _api()
    except (OSError, AttributeError, ImportError, ValueError):
        return []
    _ct, kernel, ntdll, _e = api
    frozen: dict = {}                            # pid -> (handle, start time)
    tried: set = set()

    def pause(pid: int, parent_started: Any) -> None:
        tried.add(pid)
        handle = kernel.OpenProcess(_TERMINATE | _SUSPEND_RESUME | _QUERY_LIMITED | _SYNCHRONIZE,
                                    False, pid)
        if not handle:
            return
        started = _started(api, handle)
        mine = started is not None and (parent_started is None or started >= parent_started)
        if not mine or ntdll.NtSuspendProcess(handle) != 0:
            kernel.CloseHandle(handle)
            return
        frozen[pid] = (handle, started)

    try:
        pause(root_pid, None)
        for _ in range(_ROUNDS if frozen else 0):
            listing = _children(api)
            new = [(child, frozen[parent][1]) for parent in list(frozen)
                   for child in listing.get(parent, ()) if child not in tried and child != parent]
            if not new:
                break
            for child, parent_started in new:
                pause(child, parent_started)
    except Exception:   # a failed call part-way: what is paused is still handed back, to be ended
        pass
    return [handle for handle, _s in frozen.values()]


def end_frozen(handles: list) -> int:
    """End each paused process still alive (what the tree kill missed), resume
    any that cannot be ended, close every handle; how many were left running."""
    if not handles:
        return 0
    _ct, kernel, ntdll, _e = _api()
    left = 0
    for handle in handles:
        try:
            if kernel.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT:      # still alive
                if not kernel.TerminateProcess(handle, 1):
                    ntdll.NtResumeProcess(handle)                          # never left paused
                    left += 1
        finally:
            kernel.CloseHandle(handle)
    return left
