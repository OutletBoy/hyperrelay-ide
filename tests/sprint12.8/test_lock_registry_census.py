"""Lock-registry census invariant (Track-3 S1a.2c) -- gate 2 of the S1b two-gate.

After S1a.2c, EVERY chat-file read-modify-write serializes on registry **A**
(`server.engine_rebuild.chat_file_lock`). Registry **B** (`FileLockManager` /
`state.file_lock_manager`) is reserved for NON-chat surfaces (workspace files in
`files.py`). These tests fail loudly if a future edit reintroduces a registry-B
lock on a chat path -- the structural half of the chat-lock unification.

HONEST LIMITATION: this is a SPELLED-TOKEN tripwire, not a semantic prover. A
registry-B lock whose `file_lock_manager` reference and chat-path token land on
different lines would slip the line-level check; the Task-1 reentrancy/lock-shape
audit table (in the S1a.2c handback) is the semantic layer. The file-scoped test
below is the stronger guard: chat code carries ZERO `file_lock_manager` at all.
"""
import pytest
from pathlib import Path

# testtiers (ADR-130): run at every merge (merge_check.PRODUCT_GUARDS).
pytestmark = pytest.mark.gate

_ROOT = Path(__file__).resolve().parents[2]
_SCAN_DIRS = [_ROOT / "server" / "routes", _ROOT / "server" / "engine_rebuild"]
_CHAT_TOKENS = ("chat_path", "chats_dir")

# Source-justified allow-list: files that legitimately reference file_lock_manager
# on a NON-chat surface. Every entry carries its justification (verified at source
# 2026-06-12). Adding an entry requires proving the file does not lock a chat path.
_ALLOWLIST = {
    "shared_state.py": "the `file_lock_manager = None` attribute declaration (the registry-B handle)",
    "files.py": "locks WORKSPACE files by `full_path` (never a chat file); registry B is correct there",
}


def _iter_py(dirs):
    for d in dirs:
        for p in sorted(d.glob("*.py")):
            yield p


def test_no_registry_b_lock_on_a_chat_path():
    """No `file_lock_manager` source line may also name a chat-path token."""
    offenders = []
    for p in _iter_py(_SCAN_DIRS):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if "file_lock_manager" not in line:
                continue
            if any(tok in line for tok in _CHAT_TOKENS):
                offenders.append(f"{p.name}:{n}: {line.strip()}")
    assert not offenders, (
        "registry-B (file_lock_manager) lock taken on a chat path -- chat RMW must "
        "serialize on chat_file_lock (registry A):\n" + "\n".join(offenders)
    )


def test_chat_code_is_registry_b_free():
    """Every scanned module outside the allow-list carries ZERO `file_lock_manager`
    references -- all chat locking lives on registry A. A new NON-chat user must
    add a justified allow-list entry (and prove it does not lock a chat path)."""
    leftovers = []
    for p in _iter_py(_SCAN_DIRS):
        if p.name in _ALLOWLIST:
            continue
        if "file_lock_manager" in p.read_text(encoding="utf-8"):
            leftovers.append(p.name)
    assert not leftovers, (
        "unexpected `file_lock_manager` outside the source-justified allow-list "
        "(chat code must use registry A; only a NON-chat surface may be allow-listed): "
        + ", ".join(sorted(leftovers))
    )
