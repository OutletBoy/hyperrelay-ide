"""Regression tripwires: dotfile sidecars (.fork-backup-*.json) must be
invisible to every chat-file lister.

chat_history_truncator writes its safety backup as `.fork-backup-<ts>.json`
INTO the chats dir (leading dot = hidden by convention, see
chat_history_truncator.py ~:146). Listers filtered on `*.json` only, so the
hidden sidecar (a) showed up in the /api/chats dropdown as a fake chat
(LA-reported 2026-06-11 as "normal reverts create forks"), (b) was read AND
REWRITTEN by the boot recovery scan (mutating the safety backup), (c) was
walked by the chat-search indexer. Fix: every lister excludes dotfiles.

Tripwire contract (Helper-rooted diagnosis 2026-06-11): seed a sidecar ->
assert it is ABSENT from the listing AND byte-UNCHANGED on disk.
"""

import io
import json
from pathlib import Path

SIDECAR = ".fork-backup-20260611T000000000000Z.json"

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _seed(chats_dir: Path) -> str:
    """Seed a chats dir with default.json + a hidden sidecar; return the
    sidecar's exact on-disk text for byte-equality assertions.

    The sidecar entry QUALIFIES for recovery-scan mutation (completed=False,
    no interrupted flag, text part without the marker) -- the discriminator
    that proves the scan would have rewritten the backup pre-fix.
    """
    chats_dir.mkdir(parents=True, exist_ok=True)
    (chats_dir / "default.json").write_text("[]", encoding="utf-8")
    sidecar_payload = [{
        "role": "assistant",
        "completed": False,
        "content": [{"type": "text", "text": "discarded turn"}],
    }]
    (chats_dir / SIDECAR).write_text(
        json.dumps(sidecar_payload), encoding="utf-8"
    )
    return (chats_dir / SIDECAR).read_text(encoding="utf-8")


class _FakeHandler:
    def __init__(self):
        self.wfile = io.BytesIO()

    def send_response(self, code):
        self.status = code

    def send_header(self, *args):
        pass

    def end_headers(self):
        pass


def test_api_chats_listing_excludes_dot_sidecar(tmp_path):
    from server.routes import chat as chat_routes
    from server.routes.shared_state import state

    before = _seed(tmp_path)
    old = state.chats_dir
    state.chats_dir = str(tmp_path)
    try:
        handler = _FakeHandler()
        chat_routes._get_chats(handler, {})
    finally:
        state.chats_dir = old

    payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
    assert SIDECAR not in payload["files"], (
        "hidden .fork-backup sidecar leaked into the /api/chats dropdown"
    )
    assert "default.json" in payload["files"]
    # Backup preserved on disk, untouched.
    assert (tmp_path / SIDECAR).read_text(encoding="utf-8") == before


def test_recovery_scan_skips_and_never_mutates_dot_sidecar(tmp_path):
    from server.routes.chat_history_writer import _recovery_scan_at_boot

    relay_dir = tmp_path / "relay"
    chats_dir = relay_dir / "chats"
    before = _seed(chats_dir)
    # Positive control: an IDENTICAL qualifying entry in a normal chat file
    # proves the scan ran and the mutation criteria are live -- without it,
    # the sidecar assertion below could pass vacuously.
    control = chats_dir / "control.json"
    control.write_text(json.dumps([{
        "role": "assistant",
        "completed": False,
        "content": [{"type": "text", "text": "live turn"}],
    }]), encoding="utf-8")

    _recovery_scan_at_boot(relay_dir)

    assert "[interrupted]" in control.read_text(encoding="utf-8"), (
        "positive control not mutated -- scan did not run or criteria "
        "drifted; the sidecar assertion below would be vacuous"
    )
    assert (chats_dir / SIDECAR).read_text(encoding="utf-8") == before, (
        "recovery scan MUTATED the .fork-backup safety sidecar"
    )


def test_search_workspace_walk_skips_dot_sidecar(tmp_path):
    from server.engine.context_engine.search_runtime import SearchRuntime

    class _Stub(SearchRuntime):
        def __init__(self):
            self.seen = []

        def ensure_initialized(self):
            return "stub"

        def ensure_chat_current(self, *, chat_file, workspace_dir=None,
                                chats_dir=None):
            self.seen.append(chat_file)
            return None

    _seed(tmp_path)
    runtime = _Stub()
    runtime.ensure_workspace_current(chats_dir=str(tmp_path))
    assert SIDECAR not in runtime.seen, (
        "chat-search indexer walked the hidden sidecar"
    )
    assert "default.json" in runtime.seen


def test_no_unguarded_json_globs_in_search_runtime():
    # Tier-B static tripwire covering BOTH search_runtime glob sites (the
    # :353 existing-files hit filter has no cheap behavioral harness): every
    # *.json glob line must carry a dotfile guard.
    src_path = (_REPO_ROOT / "server" / "engine" / "context_engine"
                / "search_runtime.py")
    src = src_path.read_text(encoding="utf-8")
    for lineno, line in enumerate(src.splitlines(), 1):
        if 'glob("*.json")' in line or "glob('*.json')" in line:
            assert "startswith" in line, (
                f"unguarded *.json glob at search_runtime.py:{lineno} -- "
                "dotfile sidecars would leak back in"
            )
