"""engineimports part c -- context wheel token counting moves home.

Plan: docs/PLANS/rebuild-engine/2026-11-21-engineimports-the-new-engine-stands-alone.md
Revision 2026-11-21 14:03 (part c: C1-C3): parity, seam, soft-limit route, and census tests.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _old_tokens():
    return importlib.import_module("server.engine.token_counter")


def _new_tokens():
    return importlib.import_module("server.engine_rebuild.wheel_tokens")


def _old_stats():
    return importlib.import_module("server.engine.context_stats")


def _new_stats():
    return importlib.import_module("server.engine_rebuild.wheel_stats")


def _make_workspace(tmp_path: Path, name: str = "ws") -> dict[str, Path]:
    base = tmp_path / name
    project_root = base / "project"
    pinpals_dir = project_root / ".pinpals"
    relay_dir = base / "relay"
    chats_dir = relay_dir / "chats"
    pinpals_dir.mkdir(parents=True, exist_ok=True)
    chats_dir.mkdir(parents=True, exist_ok=True)
    return {
        "project_root": project_root,
        "pinpals_dir": pinpals_dir,
        "relay_dir": relay_dir,
        "chats_dir": chats_dir,
    }


def _norm_stats(data: dict) -> str:
    return json.dumps(data, sort_keys=True, default=str)


def _run_both_stats(
    ws: dict[str, Path],
    chat_file: str,
    model: str = "gemini-2.0-flash-exp",
) -> tuple[dict, dict, dict]:
    """Run old context_stats alongside wheel_stats both with C2's one
    default and with cl100k_base pinned for byte-identical logic parity
    (masterred4 part c, C1-C2)."""
    old_mod = _old_stats()
    new_mod = _new_stats()
    new_tc = _new_tokens()
    buf_old = io.StringIO()
    buf_new = io.StringIO()
    buf_same = io.StringIO()
    with contextlib.redirect_stdout(buf_old):
        old_res = old_mod.get_comprehensive_context_stats(
            str(ws["project_root"]),
            str(ws["relay_dir"]),
            chat_file,
            model=model,
            chats_dir=str(ws["chats_dir"]),
        )
    with contextlib.redirect_stdout(buf_new):
        new_res = new_mod.get_comprehensive_context_stats(
            str(ws["project_root"]),
            str(ws["relay_dir"]),
            chat_file,
            model=model,
            chats_dir=str(ws["chats_dir"]),
        )
    with patch.object(new_tc, "_DEFAULT_ENCODING", "cl100k_base"), contextlib.redirect_stdout(buf_same):
        same_enc_res = new_mod.get_comprehensive_context_stats(
            str(ws["project_root"]),
            str(ws["relay_dir"]),
            chat_file,
            model=model,
            chats_dir=str(ws["chats_dir"]),
        )
    return old_res, new_res, same_enc_res


# ---------------------------------------------------------------------------
# Row 1: the moved wheel stats (C1)
# ---------------------------------------------------------------------------

def test_wheel_parity_no_chat(tmp_path):
    """No chat file on disk: wheel_stats keeps key/limit parity under masterred4 part c
    (C2 one default encoding) and byte-identical figures when both use cl100k_base."""
    ws = _make_workspace(tmp_path, "no_chat")
    old_res, new_res, same_res = _run_both_stats(ws, "does_not_exist.json")
    assert _norm_stats(same_res) == _norm_stats(old_res)
    assert set(new_res.keys()) == set(old_res.keys())
    assert new_res["limit"] == old_res["limit"]
    assert new_res["components"]["chat_history"] == 0
    assert new_res["has_manifest"] is False


def test_wheel_parity_torn_chat(tmp_path):
    """A chat file with broken/corrupt JSON: keeps key/limit parity under masterred4 part c
    (C2 one default encoding) and byte-identical figures when both use cl100k_base."""
    ws = _make_workspace(tmp_path, "torn_chat")
    (ws["chats_dir"] / "torn.json").write_text(
        '[{"role": "user", "content": "hello"}\nBROKEN LINE {{{',
        encoding="utf-8",
    )
    old_res, new_res, same_res = _run_both_stats(ws, "torn.json")
    assert _norm_stats(same_res) == _norm_stats(old_res)
    assert set(new_res.keys()) == set(old_res.keys())
    assert new_res["limit"] == old_res["limit"]


def test_wheel_parity_huge_chat(tmp_path):
    """A 5000-message chat: keeps key/limit parity under masterred4 part c
    (C2 one default encoding) and byte-identical figures when both use cl100k_base."""
    ws = _make_workspace(tmp_path, "huge_chat")
    messages = [
        {
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"Message {i}: brief payload.",
            "timestamp": f"2026-01-01T{(i // 3600) % 24:02d}:{(i // 60) % 60:02d}:{i % 60:02d}",
        }
        for i in range(5000)
    ]
    (ws["chats_dir"] / "huge.json").write_text(json.dumps(messages), encoding="utf-8")
    old_res, new_res, same_res = _run_both_stats(ws, "huge.json")
    assert _norm_stats(same_res) == _norm_stats(old_res)
    assert set(new_res.keys()) == set(old_res.keys())
    assert new_res["limit"] == old_res["limit"]
    assert new_res["chat_history_raw"] > 0


def test_wheel_parity_unknown_model(tmp_path):
    """An unknown model name yields the same safe floor limit (masterred4 part c, C1)
    and byte-identical figures when both use cl100k_base (C2)."""
    ws = _make_workspace(tmp_path, "unknown_model")
    (ws["chats_dir"] / "chat.json").write_text(
        json.dumps([{"role": "user", "content": "Hello unknown model"}]),
        encoding="utf-8",
    )
    old_tok = _old_tokens()
    new_tok = _new_tokens()
    assert new_tok.get_token_limit("totally-unknown-model-xyz") == old_tok.get_token_limit(
        "totally-unknown-model-xyz"
    )
    old_res, new_res, same_res = _run_both_stats(ws, "chat.json", model="totally-unknown-model-xyz")
    assert _norm_stats(same_res) == _norm_stats(old_res)
    assert set(new_res.keys()) == set(old_res.keys())
    assert new_res["limit"] == old_res["limit"]


def test_wheel_parity_checkpoint(tmp_path):
    """A checkpoint older than the chat yields the same since-checkpoint count under
    masterred4 part c (C2 one default encoding) and byte-identical figures under cl100k_base."""
    ws = _make_workspace(tmp_path, "checkpoint")
    messages = [
        {
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"Turn {i}: working on the parity check.",
            "timestamp": f"2026-01-01T00:{i:02d}:00",
        }
        for i in range(25)
    ]
    (ws["chats_dir"] / "cp_chat.json").write_text(json.dumps(messages), encoding="utf-8")

    hash_suffix = hashlib.md5("cp_chat.json".encode()).hexdigest()[:8]
    cp_dir = ws["pinpals_dir"] / "checkpoints" / f"cp_chat_{hash_suffix}"
    cp_dir.mkdir(parents=True, exist_ok=True)
    manifest = "<SESSION_MANIFEST>Summary of first 15 messages.</SESSION_MANIFEST>"
    (cp_dir / "checkpoint_001.json").write_text(
        json.dumps({
            "checkpoint_number": 1,
            "timestamp": "2026-01-01T00:15:00",
            "manifest": manifest,
            "message_count": 15,
            "raw_messages": messages[:15],
        }),
        encoding="utf-8",
    )
    (cp_dir / "state.json").write_text(
        json.dumps({
            "current_checkpoint": 1,
            "current_manifest": manifest,
            "goal": "Verify checkpoint parity",
            "last_updated": "2026-01-01T00:15:00",
            "last_checkpoint_message_count": 15,
        }),
        encoding="utf-8",
    )

    old_res, new_res, same_res = _run_both_stats(ws, "cp_chat.json")
    assert _norm_stats(same_res) == _norm_stats(old_res)
    assert set(new_res.keys()) == set(old_res.keys())
    assert new_res["has_manifest"] is True
    assert new_res["checkpoint_count"] == 1
    assert new_res["messages_since_checkpoint"] == old_res["messages_since_checkpoint"] == 10


def test_wheel_old_engine_untouched():
    """Old server/engine/token_counter.py and context_stats.py stay intact and importable."""
    old_tc_path = ROOT / "server" / "engine" / "token_counter.py"
    old_cs_path = ROOT / "server" / "engine" / "context_stats.py"
    assert old_tc_path.is_file()
    assert old_cs_path.is_file()
    old_tc = _old_tokens()
    old_cs = _old_stats()
    new_tc = _new_tokens()
    new_cs = _new_stats()
    assert old_tc is not new_tc
    assert old_cs is not new_cs
    assert old_tc.estimate_tokens("hello world") == new_tc.estimate_tokens("hello world")
    assert old_cs.ABSOLUTE_MIN_SOFT_LIMIT == new_cs.ABSOLUTE_MIN_SOFT_LIMIT


def test_wheel_parity_history_fails(tmp_path):
    """When build_context_wheel_history_stats raises, old and new fail the same way."""
    ws = _make_workspace(tmp_path, "history_fails")
    (ws["chats_dir"] / "c.json").write_text(
        json.dumps([{"role": "user", "content": "hi"}]),
        encoding="utf-8",
    )
    old_mod = _old_stats()
    new_mod = _new_stats()

    def _boom(*args, **kwargs):
        raise RuntimeError("history helper failed")

    with patch(
        "server.engine.context_engine.history_stats.build_context_wheel_history_stats",
        side_effect=_boom,
    ), patch(
        "server.engine_rebuild.history_stats.build_context_wheel_history_stats",
        side_effect=_boom,
    ):
        with pytest.raises(RuntimeError, match="history helper failed"):
            old_mod.get_comprehensive_context_stats(
                str(ws["project_root"]),
                str(ws["relay_dir"]),
                "c.json",
                chats_dir=str(ws["chats_dir"]),
            )
        with pytest.raises(RuntimeError, match="history helper failed"):
            new_mod.get_comprehensive_context_stats(
                str(ws["project_root"]),
                str(ws["relay_dir"]),
                "c.json",
                chats_dir=str(ws["chats_dir"]),
            )


def test_wheel_parity_keys_and_figures(tmp_path):
    """Full fixture project: every key, limit, and formatted string matches under
    masterred4 part c (C2 one default encoding), and figures match byte-for-byte under cl100k_base."""
    ws = _make_workspace(tmp_path, "full_fixture")
    (ws["pinpals_dir"] / "SOUL.md").write_text("# Soul\nBe concise and accurate.\n", encoding="utf-8")
    (ws["pinpals_dir"] / "customizations.json").write_text(
        json.dumps({
            "rules": [{"id": "r1", "enabled": True, "content": "Always verify parity."}],
            "workflows": [{"id": "w1", "enabled": True, "content": "Run focused tests."}],
        }),
        encoding="utf-8",
    )
    skill_dir = ws["pinpals_dir"] / "skills" / "sample-skill"
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: Sample Skill\ndescription: Parity fixture skill\n---\nInstructions.\n",
        encoding="utf-8",
    )
    (ws["relay_dir"] / "config.json").write_text(
        json.dumps({"summarizer": {"soft_token_limit": 50000}}),
        encoding="utf-8",
    )
    (ws["chats_dir"] / "main.json").write_text(
        json.dumps([
            {"role": "user", "content": "Explain how the context wheel works."},
            {"role": "assistant", "content": "It sums system prompt, skills, tools, and history."},
        ]),
        encoding="utf-8",
    )

    old_res, new_res, same_res = _run_both_stats(ws, "main.json", model="claude-sonnet-4-5")
    assert set(new_res.keys()) == set(old_res.keys())
    assert new_res["limit"] == old_res["limit"]
    assert _norm_stats(same_res) == _norm_stats(old_res)

    old_base = _old_stats().get_baseline_overhead(str(ws["project_root"]), str(ws["relay_dir"]))
    new_base = _new_stats().get_baseline_overhead(str(ws["project_root"]), str(ws["relay_dir"]))
    assert new_base > 0
    with patch.object(_new_tokens(), "_DEFAULT_ENCODING", "cl100k_base"):
        same_base = _new_stats().get_baseline_overhead(str(ws["project_root"]), str(ws["relay_dir"]))
    assert same_base == old_base

    # Runtime output parity for token_counter formatting helpers (ASCII source escapes)
    old_tc = _old_tokens()
    new_tc = _new_tokens()
    for stats_sample in [
        {"total_input_tokens": 1000, "model_context_limit": 100000, "usage_percent": 1.0, "warning": False, "danger": False},
        {"total_input_tokens": 85000, "model_context_limit": 100000, "usage_percent": 85.0, "warning": True, "danger": False},
        {"total_input_tokens": 97000, "model_context_limit": 100000, "usage_percent": 97.0, "warning": True, "danger": True},
    ]:
        assert new_tc.format_token_summary(stats_sample) == old_tc.format_token_summary(stats_sample)
    for status_name in ("ok", "warning", "summarize", "critical", "other"):
        usage = {"tokens": 50000, "limit": 100000, "percentage": 0.5, "status": status_name}
        assert new_tc.format_context_audit(usage) == old_tc.format_context_audit(usage)


# ---------------------------------------------------------------------------
# Row 2: the linear tokenizer (C2)
# ---------------------------------------------------------------------------

@pytest.fixture
def _clean_both_token_caches():
    old_tc = _old_tokens()
    new_tc = _new_tokens()
    old_saved = (dict(old_tc._encoding_cache), old_tc._tiktoken_available, old_tc._exact_mode)
    new_saved = (dict(new_tc._encoding_cache), new_tc._tiktoken_available, new_tc._exact_mode)
    yield old_tc, new_tc
    old_tc._encoding_cache.clear()
    old_tc._encoding_cache.update(old_saved[0])
    old_tc._tiktoken_available = old_saved[1]
    old_tc._exact_mode = old_saved[2]
    new_tc._encoding_cache.clear()
    new_tc._encoding_cache.update(new_saved[0])
    new_tc._tiktoken_available = new_saved[1]
    new_tc._exact_mode = new_saved[2]


def test_linear_no_tiktoken(_clean_both_token_caches, monkeypatch):
    """When tiktoken is not installed, install_linear_tokenizer returns 0."""
    from server.engine_rebuild import linear_tokenizer as lt

    _, new_tc = _clean_both_token_caches
    new_tc._encoding_cache.clear()
    monkeypatch.setitem(sys.modules, "tiktoken", None)
    assert lt.install_linear_tokenizer() == 0
    assert new_tc._encoding_cache == {}


def test_linear_installs_every_encoding(_clean_both_token_caches):
    """From an empty cache, every encoding in wheel_tokens._ENCODINGS is seeded
    (masterred4 part c, C2: _MODEL_ENCODING_MAP removed in favor of _ENCODINGS)."""
    pytest.importorskip("tiktoken")
    from server.engine_rebuild.linear_tokenizer import LinearEncoding, install_linear_tokenizer

    _, new_tc = _clean_both_token_caches
    new_tc._encoding_cache.clear()
    new_tc._tiktoken_available = None
    installed = install_linear_tokenizer()
    expected = set(new_tc._ENCODINGS)
    assert installed == len(expected)
    assert set(new_tc._encoding_cache.keys()) == expected
    assert all(isinstance(v, LinearEncoding) for v in new_tc._encoding_cache.values())


def test_linear_install_idempotent(_clean_both_token_caches):
    """Installing twice never double-wraps any LinearEncoding."""
    pytest.importorskip("tiktoken")
    from server.engine_rebuild.linear_tokenizer import (
        LinearEncoding,
        install_linear_tokenizer,
        linear_tokenizer_is_installed,
    )

    _, new_tc = _clean_both_token_caches
    new_tc._encoding_cache.clear()
    new_tc._tiktoken_available = None
    n1 = install_linear_tokenizer()
    n2 = install_linear_tokenizer()
    assert n1 >= 1 and n2 == n1
    assert linear_tokenizer_is_installed() is True
    assert all(not isinstance(e._base, LinearEncoding) for e in new_tc._encoding_cache.values())


def test_linear_patches_new_home(_clean_both_token_caches, tmp_path):
    """linear_tokenizer patches wheel_tokens._encoding_cache, never the old token_counter cache."""
    pytest.importorskip("tiktoken")
    from server.engine_rebuild.context_wheel_stats import get_comprehensive_context_stats
    from server.engine_rebuild.linear_tokenizer import LinearEncoding

    old_tc, new_tc = _clean_both_token_caches
    old_tc._encoding_cache.clear()
    new_tc._encoding_cache.clear()
    old_tc._tiktoken_available = None
    new_tc._tiktoken_available = None

    ws = _make_workspace(tmp_path, "patches_new")
    (ws["chats_dir"] / "c.json").write_text(
        json.dumps([{"role": "user", "content": "a" * 5000}]),
        encoding="utf-8",
    )

    res = get_comprehensive_context_stats(
        str(ws["project_root"]),
        str(ws["relay_dir"]),
        "c.json",
        chats_dir=str(ws["chats_dir"]),
    )
    assert res["tokens"] > 0
    assert new_tc._encoding_cache
    assert all(isinstance(v, LinearEncoding) for v in new_tc._encoding_cache.values())
    assert not any(isinstance(v, LinearEncoding) for v in old_tc._encoding_cache.values())


def test_linear_uninstall_restores(_clean_both_token_caches):
    """Uninstalling restores every wrapped encoding back to its original base object."""
    pytest.importorskip("tiktoken")
    from server.engine_rebuild.linear_tokenizer import (
        LinearEncoding,
        install_linear_tokenizer,
        linear_tokenizer_is_installed,
        uninstall_linear_tokenizer,
    )

    _, new_tc = _clean_both_token_caches
    new_tc._encoding_cache.clear()
    new_tc._tiktoken_available = None

    n = install_linear_tokenizer()
    bases = {k: v._base for k, v in new_tc._encoding_cache.items()}
    assert n >= 1

    restored = uninstall_linear_tokenizer()
    assert restored == n
    assert linear_tokenizer_is_installed() is False
    assert new_tc._encoding_cache == bases
    assert all(not isinstance(v, LinearEncoding) for v in new_tc._encoding_cache.values())


# ---------------------------------------------------------------------------
# Row 3: the soft-limit route (C2)
# ---------------------------------------------------------------------------

class _FakePostHandler:
    def __init__(self, body: dict):
        raw = json.dumps(body).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None
        self.resp_headers: list[tuple[str, str]] = []

    def send_response(self, code: int):
        self.status = code

    def send_header(self, k: str, v: str):
        self.resp_headers.append((k, v))

    def end_headers(self):
        pass

    def payload(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _call_soft_limit(monkeypatch, ws: dict[str, Path], body: dict) -> tuple[int, dict]:
    from server.routes import settings as settings_route
    from server.routes.shared_state import state

    monkeypatch.setattr(state, "relay_dir", str(ws["relay_dir"]))
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(ws["project_root"]))
    handler = _FakePostHandler(body)
    with contextlib.redirect_stdout(io.StringIO()):
        handled = settings_route._post_config_soft_limit(handler)
    assert handled is True
    return handler.status, handler.payload()


def test_settings_soft_limit_baseline_computed(tmp_path, monkeypatch):
    """When no baseline_overhead is sent, settings computes it via wheel_stats
    (masterred4 part c, C2: one default encoding, cl100k_base, for every model)."""
    ws = _make_workspace(tmp_path, "sl_computed")
    (ws["pinpals_dir"] / "SOUL.md").write_text("Guiding principles for this workspace.", encoding="utf-8")

    # Verify settings.py points at wheel_stats, not server.engine.context_stats
    settings_src = (ROOT / "server" / "routes" / "settings.py").read_text(encoding="utf-8")
    assert "from server.engine.context_stats import" not in settings_src
    assert "from server.engine_rebuild.wheel_stats import" in settings_src

    expected_base = int(_new_stats().get_baseline_overhead(str(ws["project_root"]), str(ws["relay_dir"])))
    status, payload = _call_soft_limit(
        monkeypatch, ws, {"soft_limit": 80000, "model_limit": 200000}
    )
    assert status == 200
    assert payload["status"] == "saved"
    assert payload["baseline_overhead"] == expected_base
    assert payload["baseline_overhead"] > 0


def test_settings_soft_limit_baseline_error(tmp_path, monkeypatch):
    """When wheel_stats.get_baseline_overhead raises, route falls back to baseline 0."""
    ws = _make_workspace(tmp_path, "sl_err")
    new_cs = _new_stats()
    monkeypatch.setattr(
        new_cs,
        "get_baseline_overhead",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    status, payload = _call_soft_limit(
        monkeypatch, ws, {"soft_limit": 60000, "model_limit": 200000}
    )
    assert status == 200
    assert payload["baseline_overhead"] == 0
    assert payload["dynamic_min"] == _old_stats().compute_dynamic_soft_limit_min(
        baseline_overhead=0, model_limit=200000
    )


def test_settings_soft_limit_min_same(tmp_path, monkeypatch):
    """A requested soft_limit below dynamic_min is clamped to the same dynamic minimum."""
    ws = _make_workspace(tmp_path, "sl_min")
    expected_min = _old_stats().compute_dynamic_soft_limit_min(
        baseline_overhead=12000, model_limit=200000
    )
    status, payload = _call_soft_limit(
        monkeypatch,
        ws,
        {"soft_limit": 1000, "baseline_overhead": 12000, "model_limit": 200000},
    )
    assert status == 200
    assert payload["dynamic_min"] == expected_min
    assert payload["soft_limit"] == expected_min


def test_settings_soft_limit_reply_same(tmp_path, monkeypatch):
    """Route reply matches wheel_stats calculation for a fixture project
    (masterred4 part c, C2: one default encoding, cl100k_base, for every model)."""
    ws = _make_workspace(tmp_path, "sl_reply")
    (ws["pinpals_dir"] / "SOUL.md").write_text("Fixture soul text.", encoding="utf-8")
    new_cs = _new_stats()
    expected_base = int(new_cs.get_baseline_overhead(str(ws["project_root"]), str(ws["relay_dir"])))
    expected_min = new_cs.compute_dynamic_soft_limit_min(
        baseline_overhead=expected_base, model_limit=1000000
    )
    expected_limit = max(expected_min, min(1000000, 95000))

    status, payload = _call_soft_limit(
        monkeypatch, ws, {"soft_limit": 95000, "model_limit": 1000000}
    )
    assert status == 200
    assert payload == {
        "status": "saved",
        "soft_limit": expected_limit,
        "dynamic_min": expected_min,
        "baseline_overhead": expected_base,
    }
    saved_cfg = json.loads((ws["relay_dir"] / "config.json").read_text(encoding="utf-8"))
    assert saved_cfg["summarizer"]["soft_token_limit"] == expected_limit


# ---------------------------------------------------------------------------
# Row 4: the census (C3)
# ---------------------------------------------------------------------------

def test_census_history_import_owned(tmp_path):
    """R2: wheel_stats' history import left ALLOWLIST; the 7 moved history modules import zero server.engine."""
    import test_engineimports as census

    # Part c's two old rows and wheel_stats' history_stats row must all be gone from ALLOWLIST
    assert ("server/engine_rebuild/linear_tokenizer.py", "server.engine.token_counter") not in census.ALLOWLIST
    assert ("server/engine_rebuild/context_wheel_stats.py", "server.engine.context_stats") not in census.ALLOWLIST
    hist_key = ("server/engine_rebuild/wheel_stats.py", "server.engine.context_engine.history_stats")
    assert hist_key not in census.ALLOWLIST

    # None of the 7 moved history modules appear in ALLOWLIST or import server.engine
    moved_history = [
        "server/engine_rebuild/history_stats.py",
        "server/engine_rebuild/runtime_history.py",
        "server/engine_rebuild/history_models.py",
        "server/engine_rebuild/raw_history.py",
        "server/engine_rebuild/history_builder.py",
        "server/engine_rebuild/turn_ledger.py",
        "server/engine_rebuild/llm_utils.py",
    ]
    for rel in moved_history:
        assert not any(k[0] == rel for k in census.ALLOWLIST), f"{rel} should not be in ALLOWLIST"
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        assert census._old_engine_imports_in_tree(tree, rel) == [], f"{rel} still imports server.engine"

    # wheel_stats.py itself has zero server.engine.context_engine.* imports
    ws_path = ROOT / "server" / "engine_rebuild" / "wheel_stats.py"
    ws_tree = ast.parse(ws_path.read_text(encoding="utf-8"), filename="server/engine_rebuild/wheel_stats.py")
    ws_hist_hits = [
        (ln, mod)
        for ln, mod in census._old_engine_imports_in_tree(ws_tree, "server/engine_rebuild/wheel_stats.py")
        if mod.startswith("server.engine.context_engine")
    ]
    assert ws_hist_hits == []

    # Live census across server/engine_rebuild/ is clean (zero violations, zero stale entries)
    mod_count, live_errors = census.scan_old_engine_imports(census.ENGINE_REBUILD_DIR, base_root=ROOT)
    assert mod_count >= 50
    assert live_errors == [], "\n".join(live_errors)

    # Negative polarity: re-introducing server.engine.context_engine.history_stats in wheel_stats.py fails
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    (pkg / "wheel_stats.py").write_text(
        "def a():\n"
        "    from server.engine.context_engine.history_stats import build_context_wheel_history_stats\n",
        encoding="utf-8",
    )
    _, errs = census.scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert errs == [
        "server/engine_rebuild/wheel_stats.py:2 imports server.engine.context_engine.history_stats; move it (engineimports)"
    ]
