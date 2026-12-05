"""cardrevert -- each change card's Undo undoes its own change (ide-11 follow-up).

Plan: docs/PLANS/ide-product/2026-11-18-cardrevert-each-change-card-undoes-its-own-change.md
Every test works in pytest's tmp_path; no network call, no model call.
A missing node is a FAILURE, not a skip.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import AsyncGenerator
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

import server.engine_rebuild.agent_runner as runner_mod
from server.agent_manager import AgentManager
from server.engine_rebuild import (
    approval_broker,
    mode_state,
    staging as staging_mod,
    turn_cancel,
)
from server.engine_rebuild.agent_runner import run_agent_session
from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
    newline_view,
)
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.session_read_tracker import get_default_tracker
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.stream_events import (
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnResult,
)
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.tools.bash_mutation_recorder import BashMutationRecorder
from server.engine_rebuild.tools.role_write import RoleWriteTool
from server.engine_rebuild.workload import WorkloadKind
from server.routes import engine_rebuild_revert, engine_rebuild_revert_core, shared_state as _shared_state
from server.routes.engine_rebuild_revert import REVERT_PATH
from server.routes.engine_rebuild_revert_core import revert_last

REPO_ROOT = Path(__file__).resolve().parents[1]
LATER_CHANGE_SENTENCE = "Undo the later change to this file first."


# ---------------------------------------------------------------------------
# Helpers & isolated tmp_path fixtures
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class _StubLoopConfig:
    messages: tuple[dict, ...] = ()
    model_id: str = "claude-opus-5-5"
    provider: str = "anthropic"


class _StubHandler:
    """Minimal HTTP handler stand-in for POST /api/engine-rebuild/revert/last."""

    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status: int | None = None
        self._sent_headers: list[tuple[str, str]] = []

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, name: str, value: str) -> None:
        self._sent_headers.append((name, value))

    def end_headers(self) -> None:
        pass

    @property
    def body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _post_revert(payload: dict) -> _StubHandler:
    handler = _StubHandler(json.dumps(payload).encode("utf-8"))
    handled = engine_rebuild_revert.handle_post(handler, REVERT_PATH)
    assert handled is True
    return handler


@pytest.fixture(autouse=True)
def _isolated_env(tmp_path: Path, monkeypatch):
    relay_dir = tmp_path / "_relay_isolated"
    edits_dir = relay_dir / "edits"
    chats_dir = tmp_path / "chats"
    edits_dir.mkdir(parents=True, exist_ok=True)
    chats_dir.mkdir(parents=True, exist_ok=True)

    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(relay_dir))
    monkeypatch.setattr(_shared_state.state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", str(chats_dir), raising=False)
    monkeypatch.setattr(staging_mod, "_shadow_store", None)
    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: None)

    log = get_default_edit_log()
    prev_dir = log._storage_dir
    log.set_storage_dir(edits_dir)
    log._records.clear()
    log._loaded_sessions.clear()
    if hasattr(log, "_undone_ids"):
        log._undone_ids.clear()
    if hasattr(log, "_undone_corrupt"):
        log._undone_corrupt.clear()
    try:
        yield
    finally:
        log._records.clear()
        log._loaded_sessions.clear()
        if hasattr(log, "_undone_ids"):
            log._undone_ids.clear()
        if hasattr(log, "_undone_corrupt"):
            log._undone_corrupt.clear()
        log.set_storage_dir(prev_dir)


@pytest.fixture
def sid():
    session = f"cr-{uuid.uuid4().hex[:12]}"
    yield session
    get_default_edit_log().reset_session(session)
    get_default_tracker().reset_session(session)
    for tok in list(turn_cancel._by_id.values()):
        if tok.chat_id == session:
            turn_cancel.end(tok)
    turn_cancel.clear_pending(session)
    approval_broker.cancel_approval(session)


def _turn_complete(stop_reason: str = "tool_use") -> TurnComplete:
    return TurnComplete(result=TurnResult(
        response_text="",
        thinking_text="",
        tool_calls=(),
        input_tokens=0,
        output_tokens=0,
        stop_reason=stop_reason,
        workload_kind=WorkloadKind.INTERACTIVE,
    ))


def _run_reply_blocks(
    work_dir: Path,
    session_id: str,
    blocks: list[ToolUseBlock],
    *,
    extra_tools: dict[str, BaseTool] | None = None,
) -> list[ToolResultBlock]:
    """Drive real run_agent_session -> dispatch_tool_use -> StagingArea.commit."""
    mode_state.set_mode(session_id, "bypass")
    ctx = ToolContext(
        session_id=session_id,
        agent_id="agent-cardrevert",
        working_dir=str(work_dir),
        staging_area=StagingArea(work_dir),
    )
    perm_cfg = SessionPermConfig(working_dir=str(work_dir), yolo_mode=True)
    engine = PermissionEngine(perm_cfg)
    reg = build_session_registry(perm_cfg, mode="code")
    if extra_tools:
        reg.update(extra_tools)
    approved = {b.tool_use_id for b in blocks}
    dispatcher = functools.partial(
        dispatch_tool_use,
        registry=reg,
        permission_engine=engine,
        approved_ids=approved,
    )
    scripted = [[*blocks, _turn_complete("tool_use")], [_turn_complete("end_turn")]]
    idx = {"i": 0}

    async def _fake(_cfg) -> AsyncGenerator[Any, None]:
        cur = min(idx["i"], len(scripted) - 1)
        idx["i"] += 1
        for ev in scripted[cur]:
            yield ev

    async def _go() -> list[ToolResultBlock]:
        out: list[ToolResultBlock] = []
        with mock.patch.object(runner_mod, "run_agent_loop", _fake):
            async for ev in run_agent_session(_StubLoopConfig(), ctx, dispatcher, registry=reg):
                if isinstance(ev, ToolResultBlock):
                    out.append(ev)
        return out

    results = asyncio.run(_go())
    for res in results:
        assert not res.is_error, f"Tool call {res.tool_use_id} failed: {res.content}"
    return results


def _mark_read(session_id: str, path: Path) -> None:
    get_default_tracker().record_read(session_id, str(path.absolute()))


def _node() -> str:
    node = shutil.which("node")
    assert node, "node is not on PATH, so the card tests cannot run. Missing node is a FAILURE, not a skip."
    return node


def _run_node_mjs(tmp_path: Path, name: str, script_body: str) -> str:
    script_path = tmp_path / name
    script_path.write_text(script_body, encoding="utf-8")
    done = subprocess.run(
        [_node(), "--test", str(script_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        cwd=str(REPO_ROOT),
        env=dict(os.environ),
    )
    out = done.stdout + done.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert done.returncode == 0, f"node --test failed: {failing}\n{out[-4000:]}"
    assert re.search(r"^# fail 0$", out, flags=re.M), out[-2000:]
    assert re.search(r"^# skipped 0$", out, flags=re.M), out[-2000:]
    return out


# ---------------------------------------------------------------------------
# Row 1: the card's tool_use_id (C2, C3, C4)
# ---------------------------------------------------------------------------


def test_no_tool_use_id_reverts_newest(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "notes.txt"
    target.write_text("v0\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_1", name="file_edit", input={"path": "notes.txt", "old_str": "v0", "new_str": "v1"}),
        ToolUseBlock(tool_use_id="tu_2", name="file_edit", input={"path": "notes.txt", "old_str": "v1", "new_str": "v2"}),
    ])
    assert target.read_text(encoding="utf-8") == "v2\n"

    # Missing tool_use_id in HTTP request -> reverts newest (tu_2 -> v1).
    resp_missing = _post_revert({"session_id": sid, "path": "notes.txt"})
    assert resp_missing.status == 200
    assert resp_missing.body["kind"] == "reverted"
    assert target.read_text(encoding="utf-8") == "v1\n"
    _mark_read(sid, target)   # readfresh F2: the AI reads the reverted file before editing it again

    # Empty string "" in both revert_last and HTTP request -> as not sent (reverts newest).
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_3", name="file_edit", input={"path": "notes.txt", "old_str": "v1", "new_str": "v3"}),
    ])
    res_empty = revert_last(sid, "notes.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="")
    assert res_empty.reverted is True and res_empty.kind == "reverted"
    assert target.read_text(encoding="utf-8") == "v1\n"

    resp_empty = _post_revert({"session_id": sid, "path": "notes.txt", "tool_use_id": ""})
    assert resp_empty.status == 200
    assert resp_empty.body["kind"] == "reverted"
    assert target.read_text(encoding="utf-8") == "v0\n"


def test_bad_tool_use_id_is_refused(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "notes.txt"
    target.write_text("v0\n", encoding="utf-8")
    _mark_read(sid, target)
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_ok", name="file_edit", input={"path": "notes.txt", "old_str": "v0", "new_str": "v1"}),
    ])

    bad_values: list[Any] = [123, True, ["tu_ok"], {"id": "tu_ok"}, "x" * 10_000]
    for bad in bad_values:
        resp = _post_revert({"session_id": sid, "path": "notes.txt", "tool_use_id": bad})
        assert resp.status == 400, f"expected 400 for {type(bad).__name__}, got {resp.status}"
        assert resp.body["ok"] is False
        assert resp.body["kind"] == "validation"
        assert target.read_text(encoding="utf-8") == "v1\n"

        direct = revert_last(sid, "notes.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id=bad)
        assert direct.ok is False and direct.reverted is False
        assert direct.kind == "validation"
        assert target.read_text(encoding="utf-8") == "v1\n"

    assert len(get_default_edit_log().all_records_for_session(sid)) == 1


def test_other_session_id_not_found(tmp_path: Path, sid: str) -> None:
    other_sid = f"{sid}-other"
    try:
        target = tmp_path / "shared.txt"
        target.write_text("v0\n", encoding="utf-8")
        _mark_read(sid, target)

        _run_reply_blocks(tmp_path, sid, [
            ToolUseBlock(tool_use_id="tu_sess_a", name="file_edit", input={"path": "shared.txt", "old_str": "v0", "new_str": "v1"}),
        ])
        _mark_read(other_sid, target)   # readfresh F2: the second chat reads after the first one changed it
        _run_reply_blocks(tmp_path, other_sid, [
            ToolUseBlock(tool_use_id="tu_sess_b", name="file_edit", input={"path": "shared.txt", "old_str": "v1", "new_str": "v2"}),
        ])

        # Asking other_sid to undo sid's tool_use_id must NOT pop other_sid's record.
        resp = _post_revert({"session_id": other_sid, "path": "shared.txt", "tool_use_id": "tu_sess_a"})
        assert resp.status == 200
        assert resp.body["reverted"] is False
        assert resp.body["kind"] == "no_history"
        assert target.read_text(encoding="utf-8") == "v2\n"
        assert len(get_default_edit_log().all_records_for_session(sid)) == 1
        assert len(get_default_edit_log().all_records_for_session(other_sid)) == 1
    finally:
        get_default_edit_log().reset_session(other_sid)
        get_default_tracker().reset_session(other_sid)


def test_double_undo_says_already_undone(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "double.txt"
    target.write_text("v0\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_older", name="file_edit", input={"path": "double.txt", "old_str": "v0", "new_str": "v1"}),
        ToolUseBlock(tool_use_id="tu_newer", name="file_edit", input={"path": "double.txt", "old_str": "v1", "new_str": "v2"}),
    ])

    first = _post_revert({"session_id": sid, "path": "double.txt", "tool_use_id": "tu_newer"})
    assert first.status == 200 and first.body["kind"] == "reverted"
    assert target.read_text(encoding="utf-8") == "v1\n"

    # Clicking Undo a second time on tu_newer must report no_history ("Already reverted."),
    # NOT silently undo tu_older!
    second = _post_revert({"session_id": sid, "path": "double.txt", "tool_use_id": "tu_newer"})
    assert second.status == 200
    assert second.body["reverted"] is False
    assert second.body["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1\n"
    remaining = get_default_edit_log().all_records_for_session(sid)
    assert len(remaining) == 1 and remaining[0].tool_use_id == "tu_older"


def test_first_card_undo_waits_for_the_later_change(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "chain.txt"
    target.write_text("alpha = 1\nbeta = 1\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_first", name="file_edit", input={"path": "chain.txt", "old_str": "alpha = 1", "new_str": "alpha = 2"}),
        ToolUseBlock(tool_use_id="tu_second", name="file_edit", input={"path": "chain.txt", "old_str": "beta = 1", "new_str": "beta = 2"}),
    ])
    assert target.read_text(encoding="utf-8") == "alpha = 2\nbeta = 2\n"

    refused = _post_revert({"session_id": sid, "path": "chain.txt", "tool_use_id": "tu_first"})
    assert refused.status == 409
    assert refused.body["ok"] is False
    assert refused.body["reverted"] is False
    assert refused.body["kind"] == "later_change_first"
    assert refused.body["error"] == LATER_CHANGE_SENTENCE
    assert target.read_text(encoding="utf-8") == "alpha = 2\nbeta = 2\n"
    assert [r.tool_use_id for r in get_default_edit_log().all_records_for_session(sid)] == ["tu_first", "tu_second"]


def test_undo_newest_first_then_older(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "order.txt"
    target.write_text("alpha = 1\nbeta = 1\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_1", name="file_edit", input={"path": "order.txt", "old_str": "alpha = 1", "new_str": "alpha = 2"}),
        ToolUseBlock(tool_use_id="tu_2", name="file_edit", input={"path": "order.txt", "old_str": "beta = 1", "new_str": "beta = 2"}),
    ])

    r_second = revert_last(sid, "order.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_2")
    assert r_second.reverted is True and r_second.kind == "reverted"
    assert target.read_text(encoding="utf-8") == "alpha = 2\nbeta = 1\n"

    r_first = revert_last(sid, "order.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_1")
    assert r_first.reverted is True and r_first.kind == "reverted"
    assert target.read_text(encoding="utf-8") == "alpha = 1\nbeta = 1\n"
    assert get_default_edit_log().all_records_for_session(sid) == []


def test_failed_undo_leaves_file_and_record(tmp_path: Path, sid: str, monkeypatch) -> None:
    target = tmp_path / "safe.txt"
    target.write_text("v0\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_1", name="file_edit", input={"path": "safe.txt", "old_str": "v0", "new_str": "v1"}),
        ToolUseBlock(tool_use_id="tu_2", name="file_edit", input={"path": "safe.txt", "old_str": "v1", "new_str": "v2"}),
    ])

    def _boom(_path: str, _data: bytes) -> None:
        raise OSError("simulated mid-undo write failure")

    monkeypatch.setattr(engine_rebuild_revert_core, "atomic_write_bytes", _boom)
    failed = revert_last(sid, "safe.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_2")
    assert failed.ok is False and failed.reverted is False
    assert failed.kind == "atomic_write_failed"
    assert target.read_text(encoding="utf-8") == "v2\n"
    assert [r.tool_use_id for r in get_default_edit_log().all_records_for_session(sid)] == ["tu_1", "tu_2"]

    # Older card is STILL blocked by tu_2 while tu_2 remains un-reverted.
    blocked = revert_last(sid, "safe.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_1")
    assert blocked.kind == "later_change_first"


_JS_DOM_PREAMBLE = r"""
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const REPO_ROOT = __REPO_ROOT__;

function makeEl(tag, attrs = {}) {
    const attrMap = new Map(Object.entries(attrs));
    const el = {
        tagName: String(tag || 'DIV').toUpperCase(),
        className: attrs.class || '',
        parentNode: null,
        children: [],
        _innerHTML: '',
        set innerHTML(val) {
            this._innerHTML = String(val == null ? '' : val);
            this.children = parseChildren(this._innerHTML, this);
        },
        get innerHTML() {
            return this._innerHTML;
        },
        getAttribute(name) {
            if (name === 'class') return this.className || null;
            return attrMap.has(name) ? attrMap.get(name) : null;
        },
        setAttribute(name, val) {
            const s = String(val);
            if (name === 'class') this.className = s;
            attrMap.set(name, s);
        },
        removeAttribute(name) {
            if (name === 'class') this.className = '';
            attrMap.delete(name);
        },
        hasAttribute(name) {
            return attrMap.has(name);
        },
        appendChild(child) {
            child.parentNode = this;
            this.children.push(child);
            return child;
        },
        removeChild(child) {
            const idx = this.children.indexOf(child);
            if (idx >= 0) this.children.splice(idx, 1);
            child.parentNode = null;
            return child;
        },
        remove() {
            if (this.parentNode) this.parentNode.removeChild(this);
        },
        insertAdjacentHTML(pos, html) {
            const parsed = parseChildren(html, pos === 'beforeend' ? this : this.parentNode);
            if (pos === 'beforeend') {
                for (const c of parsed) this.appendChild(c);
            } else if (pos === 'afterend' && this.parentNode) {
                const idx = this.parentNode.children.indexOf(this);
                for (let i = 0; i < parsed.length; i++) {
                    parsed[i].parentNode = this.parentNode;
                    this.parentNode.children.splice(idx + 1 + i, 0, parsed[i]);
                }
            }
        },
        querySelector(sel) {
            return this.querySelectorAll(sel)[0] || null;
        },
        querySelectorAll(sel) {
            const out = [];
            walk(this, (node) => {
                if (node !== this && matches(node, sel)) out.push(node);
            });
            return out;
        },
    };
    return el;
}

function walk(node, fn) {
    fn(node);
    for (const c of (node.children || [])) walk(c, fn);
}

function matches(node, sel) {
    const trcId = sel.match(/^\[data-tool-use-id="([^"]+)"\]$/);
    if (trcId) return node.getAttribute('data-tool-use-id') === trcId[1];
    if (sel === '.fdc-root[data-fdc-path]') {
        return hasClass(node, 'fdc-root') && node.getAttribute('data-fdc-path') !== null;
    }
    if (sel === '.file-diff-card' || sel === '.fdc-root') {
        return hasClass(node, sel.slice(1));
    }
    if (sel.startsWith('.')) {
        return hasClass(node, sel.slice(1));
    }
    return false;
}

function hasClass(node, cls) {
    return String(node.className || '').split(/\s+/).includes(cls);
}

function parseAttrs(raw) {
    const out = {};
    const re = /([a-zA-Z0-9_-]+)="([^"]*)"/g;
    let m;
    while ((m = re.exec(raw)) !== null) {
        out[m[1]] = m[2]
            .replace(/&quot;/g, '"')
            .replace(/&#39;/g, "'")
            .replace(/&lt;/g, '<')
            .replace(/&gt;/g, '>')
            .replace(/&amp;/g, '&');
    }
    return out;
}

function extractBalancedDiv(html, startIdx) {
    const tagRe = /<\/?div\b[^>]*>/gi;
    tagRe.lastIndex = startIdx;
    let depth = 0;
    let openEnd = -1;
    let m;
    while ((m = tagRe.exec(html)) !== null) {
        if (m[0].startsWith('</')) {
            depth--;
            if (depth === 0) {
                return { inner: html.slice(openEnd, m.index), end: tagRe.lastIndex };
            }
        } else {
            if (depth === 0) openEnd = tagRe.lastIndex;
            depth++;
        }
    }
    return null;
}

function parseChildren(html, parent) {
    const nodes = [];
    const topDivRe = /<div\b([^>]*)>/gi;
    let m;
    while ((m = topDivRe.exec(html)) !== null) {
        const balanced = extractBalancedDiv(html, m.index);
        if (!balanced) break;
        const attrs = parseAttrs(m[1]);
        const el = makeEl('div', attrs);
        el.parentNode = parent || null;
        el._innerHTML = balanced.inner;
        el.children = parseChildren(balanced.inner, el);
        nodes.push(el);
        topDivRe.lastIndex = balanced.end;
    }
    return nodes;
}

globalThis.window = {
    currentChat: 'session_chat.json',
    CSS: { escape: (v) => String(v).replace(/(["'\\])/g, '\\$1') },
};
globalThis.document = {
    addEventListener() {},
    removeEventListener() {},
};

function modUrl(rel) {
    return pathToFileURL(path.join(REPO_ROOT, rel)).href;
}

function makeEnvelope(filePath, sessionId, oldText = 'old', newText = 'new') {
    return JSON.stringify({
        summary: `applied edit to '${filePath}'`,
        diff: {
            path: filePath,
            operation: 'edit',
            lines: [
                { kind: 'deletion', old_lineno: 1, new_lineno: null, text: oldText },
                { kind: 'addition', old_lineno: null, new_lineno: 1, text: newText },
            ],
            old_line_count: 1,
            new_line_count: 1,
            is_create: false,
        },
        session_id: sessionId,
    });
}
"""


def test_card_shows_the_server_sentence(tmp_path: Path) -> None:
    preamble = _JS_DOM_PREAMBLE.replace("__REPO_ROOT__", json.dumps(str(REPO_ROOT)))
    script = preamble + r"""
const reqModPath = path.join(REPO_ROOT, 'js', 'components', 'file-diff-card-revert-request.js');
const fdcModPath = path.join(REPO_ROOT, 'js', 'components', 'file-diff-card.js');

test('new module exists, is imported by file-diff-card.js, and shrinks file-diff-card.js below 748 lines', () => {
    assert.equal(fs.existsSync(reqModPath), true, 'file-diff-card-revert-request.js must exist');
    const fdcSrc = fs.readFileSync(fdcModPath, 'utf-8');
    assert.match(fdcSrc, /from\s+['"]\.\/file-diff-card-revert-request\.js['"]/);
    const fdcLines = fdcSrc.split(/\r?\n/).length;
    // Note: trailing newline split check -- count actual lines the way wc -l / splitlines does.
    const lineCount = fdcSrc.endsWith('\n') ? fdcLines - 1 : fdcLines;
    assert.equal(lineCount < 748, true, `file-diff-card.js must end smaller than 748 lines, got ${lineCount}`);
});

test('card reads tool_use_id from tool-result block, shows server refusal sentence, falls back when absent, and dims no card on refusal', async () => {
    await import(modUrl('js/components/file-diff-card-revert-request.js'));
    const FDC = await import(modUrl('js/components/file-diff-card.js'));
    const TRC = await import(modUrl('js/components/tool-result-card.js'));

    // Wire real staleness walk from app.js behaviour so we verify no sibling is dimmed.
    globalThis.window.applyDiffCardStaleness = (scopeEl) => {
        const cards = scopeEl.querySelectorAll('.fdc-root[data-fdc-path]');
        const latest = new Map();
        for (const c of cards) {
            if (c.getAttribute('data-fdc-state') === 'reverted') continue;
            latest.set(c.getAttribute('data-fdc-path'), c);
        }
        for (const c of cards) {
            if (latest.get(c.getAttribute('data-fdc-path')) === c) c.removeAttribute('data-fdc-stale');
            else c.setAttribute('data-fdc-stale', 'true');
        }
    };

    const chatStream = makeEl('div', { class: 'chat-stream' });
    TRC.mountToolResultCard(chatStream, { toolUseId: 'call_first_1', toolName: 'file_edit', toolInput: { path: 'src/app.py' } });
    TRC.resolveToolResultCard(chatStream, {
        toolUseId: 'call_first_1',
        toolName: 'file_edit',
        content: makeEnvelope('src/app.py', 'sess_ui_1', 'a = 1', 'a = 2'),
        isError: false,
    });
    TRC.mountToolResultCard(chatStream, { toolUseId: 'call_second_2', toolName: 'file_edit', toolInput: { path: 'src/app.py' } });
    TRC.resolveToolResultCard(chatStream, {
        toolUseId: 'call_second_2',
        toolName: 'file_edit',
        content: makeEnvelope('src/app.py', 'sess_ui_1', 'b = 1', 'b = 2'),
        isError: false,
    });

    const trcFirst = chatStream.querySelector('[data-tool-use-id="call_first_1"]');
    const trcSecond = chatStream.querySelector('[data-tool-use-id="call_second_2"]');
    const cardFirst = trcFirst.querySelector('.file-diff-card');
    const cardSecond = trcSecond.querySelector('.file-diff-card');
    assert.ok(cardFirst && cardSecond);

    // Clicking Undo on first card sends call_first_1 and shows server sentence on refusal.
    let sentBody = null;
    FDC.applyRevertAction(cardFirst, 'show-confirm');
    await FDC.applyRevertAction(cardFirst, 'commit', {
        fetch: async (_url, opts) => {
            sentBody = JSON.parse(opts.body);
            return {
                ok: false,
                status: 409,
                json: async () => ({
                    ok: false,
                    reverted: false,
                    kind: 'later_change_first',
                    error: 'Undo the later change to this file first.',
                }),
            };
        },
    });

    assert.deepEqual(sentBody, {
        session_id: 'sess_ui_1',
        path: 'src/app.py',
        chat_file: 'session_chat.json',
        tool_use_id: 'call_first_1',
    });

    const footerFirst = cardFirst.querySelector('.fdc-footer');
    assert.equal(footerFirst.getAttribute('data-fdc-revert-state'), 'block');
    assert.match(footerFirst.innerHTML, /fdc-revert-block/);
    assert.match(footerFirst.innerHTML, /Undo the later change to this file first\./);
    assert.match(footerFirst.innerHTML, /Dismiss/);

    // Neither card is dimmed on a refused undo.
    assert.equal(cardFirst.getAttribute('data-fdc-state'), null);
    assert.equal(cardSecond.getAttribute('data-fdc-state'), null);

    // Server HTML-escapes any unsafe characters in server error text.
    FDC.applyRevertAction(cardFirst, 'response', {
        response: { ok: false, reverted: false, kind: 'hash_mismatch', error: 'Refused <tag> & "quote"' },
    });
    assert.match(footerFirst.innerHTML, /Refused &lt;tag&gt; &amp; &quot;quote&quot;/);
    assert.equal(footerFirst.innerHTML.includes('<tag>'), false);

    // When server sends no error sentence, card falls back to its own text as today.
    FDC.applyRevertAction(cardFirst, 'response', {
        response: { ok: false, reverted: false, kind: 'hash_mismatch' },
    });
    assert.match(footerFirst.innerHTML, /app\.py/);
    assert.match(footerFirst.innerHTML, /was modified outside this chat/);

    // Standalone/legacy card with no enclosing tool-result block sends empty tool_use_id.
    const standaloneWrap = makeEl('div', {});
    standaloneWrap.innerHTML = FDC.renderHtml(makeEnvelope('src/legacy.py', 'sess_ui_1'));
    const standaloneCard = standaloneWrap.querySelector('.file-diff-card');
    let legacyBody = null;
    await FDC.applyRevertAction(standaloneCard, 'commit', {
        fetch: async (_url, opts) => {
            legacyBody = JSON.parse(opts.body);
            return { ok: true, status: 200, json: async () => ({ ok: true, reverted: true, kind: 'reverted', edit_id: 'e1' }) };
        },
    });
    assert.equal(legacyBody.tool_use_id, '');
    assert.equal(standaloneCard.getAttribute('data-fdc-state'), 'reverted');
});
"""
    _run_node_mjs(tmp_path, "cardrevert_ui.mjs", script)


# ---------------------------------------------------------------------------
# Row 2: the record's tool_use_id (C1)
# ---------------------------------------------------------------------------


def test_old_record_without_id_loads(tmp_path: Path, sid: str) -> None:
    ctx_default = ToolContext(session_id=sid, agent_id="ag", working_dir=str(tmp_path))
    assert ctx_default.tool_use_id == ""

    target = tmp_path / "legacy.txt"
    target.write_text("v2\n", encoding="utf-8")

    # Write a pre-cardrevert session JSON without any "tool_use_id" key.
    legacy_payload = [
        {
            "edit_id": "11111111111111111111111111111111",
            "session_id": sid,
            "timestamp_iso": "2026-11-18T01:00:00+00:00",
            "path": "legacy.txt",
            "path_portable": True,
            "origin_project": None,
            "operation": "edit",
            "pre_content": "v0\n",
            "pre_content_hash": compute_content_hash("v0\n"),
            "post_content_hash": compute_content_hash("v1\n"),
            "is_create": False,
            "agent_id": None,
        },
        {
            "edit_id": "22222222222222222222222222222222",
            "session_id": sid,
            "timestamp_iso": "2026-11-18T01:01:00+00:00",
            "path": "legacy.txt",
            "path_portable": True,
            "origin_project": None,
            "operation": "edit",
            "pre_content": "v1\n",
            "pre_content_hash": compute_content_hash("v1\n"),
            "post_content_hash": compute_content_hash("v2\n"),
            "is_create": False,
            "agent_id": None,
        },
    ]
    edits_file = Path(_shared_state.state.relay_dir) / "edits" / f"{sid}.json"
    edits_file.write_text(json.dumps(legacy_payload), encoding="utf-8")

    log = get_default_edit_log()
    loaded = log.all_records_for_session(sid)
    assert len(loaded) == 2
    assert loaded[0].tool_use_id == "" and loaded[1].tool_use_id == ""

    # An old chat's card (even when its stored chat block had a tool_use_id while its
    # pre-cardrevert EditLog record has tool_use_id == "") still undoes the newest change!
    res1 = _post_revert({"session_id": sid, "path": "legacy.txt", "tool_use_id": "call_from_old_chat"})
    assert res1.status == 200 and res1.body["kind"] == "reverted"
    assert target.read_text(encoding="utf-8") == "v1\n"

    # And with no tool_use_id sent at all -> undoes the remaining newest record.
    res2 = _post_revert({"session_id": sid, "path": "legacy.txt"})
    assert res2.status == 200 and res2.body["kind"] == "reverted"
    assert target.read_text(encoding="utf-8") == "v0\n"


def test_tool_use_id_survives_restart(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "restart.txt"
    target.write_text("line1\nline2\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_persisted_1", name="file_edit", input={"path": "restart.txt", "old_str": "line1", "new_str": "LINE1"}),
        ToolUseBlock(tool_use_id="tu_persisted_2", name="file_edit", input={"path": "restart.txt", "old_str": "line2", "new_str": "LINE2"}),
    ])

    # Simulate IDE restart: wipe in-memory EditLog cache so records reload from disk JSON.
    log = get_default_edit_log()
    log._records.clear()
    log._loaded_sessions.clear()

    reloaded = log.all_records_for_session(sid)
    assert [r.tool_use_id for r in reloaded] == ["tu_persisted_1", "tu_persisted_2"]

    refused = revert_last(sid, "restart.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_persisted_1")
    assert refused.reverted is False and refused.kind == "later_change_first"
    assert refused.error == LATER_CHANGE_SENTENCE

    ok2 = revert_last(sid, "restart.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_persisted_2")
    assert ok2.reverted is True
    ok1 = revert_last(sid, "restart.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_persisted_1")
    assert ok1.reverted is True
    assert target.read_text(encoding="utf-8") == "line1\nline2\n"


def test_same_text_twice_each_card_its_own(tmp_path: Path, sid: str) -> None:
    """A -> B -> A -> B on one file: identical post_content_hash on card 1 and card 3,
    yet each card undoes only its own record (no content-hash guessing)."""
    target = tmp_path / "oscillate.txt"
    target.write_text("A\n", encoding="utf-8")
    _mark_read(sid, target)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_ab_1", name="file_edit", input={"path": "oscillate.txt", "old_str": "A", "new_str": "B"}),
        ToolUseBlock(tool_use_id="tu_ba_2", name="file_edit", input={"path": "oscillate.txt", "old_str": "B", "new_str": "A"}),
        ToolUseBlock(tool_use_id="tu_ab_3", name="file_edit", input={"path": "oscillate.txt", "old_str": "A", "new_str": "B"}),
    ])
    assert target.read_text(encoding="utf-8") == "B\n"

    records = get_default_edit_log().all_records_for_session(sid)
    assert [r.tool_use_id for r in records] == ["tu_ab_1", "tu_ba_2", "tu_ab_3"]
    assert records[0].post_content_hash == records[2].post_content_hash

    # Card 1 left "B\n" AND disk is currently "B\n", yet card 1 MUST NOT undo while card 2 & 3 stand!
    refused = revert_last(sid, "oscillate.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_ab_1")
    assert refused.reverted is False
    assert refused.kind == "later_change_first"
    assert refused.error == LATER_CHANGE_SENTENCE
    assert target.read_text(encoding="utf-8") == "B\n"

    # Card 3 undoes its own B -> A, leaving cards 1 & 2 intact.
    u3 = revert_last(sid, "oscillate.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_ab_3")
    assert u3.reverted is True and u3.edit_id == records[2].edit_id
    assert target.read_text(encoding="utf-8") == "A\n"

    # Card 2 then Card 1 walk back A -> B -> A.
    u2 = revert_last(sid, "oscillate.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_ba_2")
    assert u2.reverted is True and u2.edit_id == records[1].edit_id
    assert target.read_text(encoding="utf-8") == "B\n"

    u1 = revert_last(sid, "oscillate.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_ab_1")
    assert u1.reverted is True and u1.edit_id == records[0].edit_id
    assert target.read_text(encoding="utf-8") == "A\n"


# ---------------------------------------------------------------------------
# Row 3: shell command & role_write hash the newline view (C5)
# ---------------------------------------------------------------------------


def test_shell_change_crlf_file_undoes(tmp_path: Path, sid: str) -> None:
    log = get_default_edit_log()

    # 1. No newline at all -> hashes and undoes as today.
    no_nl = tmp_path / "nonewline.txt"
    no_nl.write_bytes(b"before-no-nl")
    rec_no_nl = BashMutationRecorder(str(tmp_path), sid, edit_log=log)
    rec_no_nl.capture_pre()
    no_nl.write_bytes(b"after-no-nl")
    assert rec_no_nl.commit_post() == 1
    res_no_nl = revert_last(sid, "nonewline.txt", str(tmp_path), str(tmp_path / "chats"))
    assert res_no_nl.reverted is True, res_no_nl.error
    assert no_nl.read_bytes() == b"before-no-nl"

    # 2. Windows CRLF file -> undo works instead of "modified externally", keeping CRLF bytes.
    crlf = tmp_path / "win.bat"
    crlf.write_bytes(b"@echo off\r\nset A=1\r\n")
    rec_crlf = BashMutationRecorder(str(tmp_path), sid, edit_log=log)
    rec_crlf.capture_pre()
    crlf.write_bytes(b"@echo off\r\nset A=2\r\n")
    assert rec_crlf.commit_post() == 1
    res_crlf = revert_last(sid, "win.bat", str(tmp_path), str(tmp_path / "chats"))
    assert res_crlf.reverted is True, res_crlf.error
    assert crlf.read_bytes() == b"@echo off\r\nset A=1\r\n"

    # 3. Huge CRLF file -> one pass hash over newline_view and clean byte-exact undo.
    huge = tmp_path / "huge_crlf.txt"
    huge_before = b"row-0123456789\r\n" * 20_000
    huge_after = huge_before + b"tail-row\r\n"
    huge.write_bytes(huge_before)
    rec_huge = BashMutationRecorder(str(tmp_path), sid, edit_log=log)
    rec_huge.capture_pre()
    huge.write_bytes(huge_after)
    assert rec_huge.commit_post() == 1
    res_huge = revert_last(sid, "huge_crlf.txt", str(tmp_path), str(tmp_path / "chats"))
    assert res_huge.reverted is True, res_huge.error
    assert huge.read_bytes() == huge_before


def test_shell_change_mixed_endings_undoes(tmp_path: Path, sid: str) -> None:
    mixed = tmp_path / "mixed.txt"
    before = b"crlf-line\r\nlf-line\ncr-only\rend\r\n"
    after = b"crlf-line\r\nLF-CHANGED\ncr-only\rend\r\n"
    mixed.write_bytes(before)

    rec = BashMutationRecorder(str(tmp_path), sid, edit_log=get_default_edit_log())
    rec.capture_pre()
    mixed.write_bytes(after)
    assert rec.commit_post() == 1

    res = revert_last(sid, "mixed.txt", str(tmp_path), str(tmp_path / "chats"))
    assert res.reverted is True, res.error
    assert mixed.read_bytes() == before


def test_role_write_crlf_file_undoes(tmp_path: Path, sid: str, monkeypatch) -> None:
    """A role file saved with Windows line endings comes back byte for byte from the Undo of
    the AI's change to it. persona-c2a: role_write writes the role FILE
    (<home>/roles/<id>.md), never roles.json, so the CRLF case is pointed at that file."""
    from server.engine_rebuild.persona import places
    from server.routes import shared_state

    relay_dir = tmp_path / "role_relay"
    relay_dir.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "persona-home"
    monkeypatch.setenv(places.HOME_ENV, str(home))
    monkeypatch.setattr(shared_state.state, "relay_dir", str(relay_dir), raising=False)
    role_file = home / "roles" / "qa-helper.md"
    role_file.parent.mkdir(parents=True)
    original_crlf = (
        b"---\r\n"
        b"name: QA Helper\r\n"
        b"description: Checks Windows CRLF undo\r\n"
        b"---\r\n"
        b"Be thorough.\r\n"
        b"Check twice.\r\n"
    )
    role_file.write_bytes(original_crlf)

    ctx = ToolContext(
        session_id=sid,
        agent_id="agent-role",
        working_dir=str(tmp_path),
    )
    tool_res = RoleWriteTool().execute(
        {"action": "update", "role_id": "qa-helper", "system_instruction": "Be brief."},
        ctx,
    )
    assert tool_res.is_error is False, tool_res.content
    assert role_file.read_bytes() != original_crlf

    records = get_default_edit_log().all_records_for_session(sid)
    assert len(records) == 1 and records[0].is_create is False
    post_text = role_file.read_bytes().decode("utf-8")
    assert records[0].post_content_hash == compute_content_hash(newline_view(post_text))

    undone = revert_last(sid, str(role_file), str(tmp_path), str(tmp_path / "chats"))
    assert undone.reverted is True, undone.error
    assert role_file.read_bytes() == original_crlf


# ---------------------------------------------------------------------------
# Edge-case hunt (each bullet in the plan is a dedicated test)
# ---------------------------------------------------------------------------


def test_two_chats_on_one_file(tmp_path: Path, sid: str) -> None:
    chat2 = f"{sid}-chat2"
    try:
        shared = tmp_path / "shared_doc.txt"
        shared.write_text("v0\n", encoding="utf-8")
        _mark_read(sid, shared)

        _run_reply_blocks(tmp_path, sid, [
            ToolUseBlock(tool_use_id="tu_c1", name="file_edit", input={"path": "shared_doc.txt", "old_str": "v0", "new_str": "v1"}),
        ])
        _mark_read(chat2, shared)   # readfresh F2: the second chat reads after the first one changed it
        _run_reply_blocks(tmp_path, chat2, [
            ToolUseBlock(tool_use_id="tu_c2", name="file_edit", input={"path": "shared_doc.txt", "old_str": "v1", "new_str": "v2"}),
        ])

        # Chat 1's card finds its own record (tu_c1), sees the file is at v2 (not v1), and blocks.
        blocked_by_other_chat = revert_last(
            sid, "shared_doc.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_c1"
        )
        assert blocked_by_other_chat.reverted is False
        assert blocked_by_other_chat.kind == "hash_mismatch"
        assert shared.read_text(encoding="utf-8") == "v2\n"

        # If an unrecorded external edit changes the file, Chat 2's card says "modified externally".
        shared.write_text("manual edit\n", encoding="utf-8")
        blocked_ext = revert_last(
            chat2, "shared_doc.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_c2"
        )
        assert blocked_ext.reverted is False
        assert blocked_ext.kind == "hash_mismatch"
        assert "modified externally" in (blocked_ext.error or "")

        # Restore v2, undo Chat 2's card, then undo Chat 1's card.
        shared.write_text("v2\n", encoding="utf-8")
        assert revert_last(chat2, "shared_doc.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_c2").reverted
        assert revert_last(sid, "shared_doc.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_c1").reverted
        assert shared.read_text(encoding="utf-8") == "v0\n"
    finally:
        get_default_edit_log().reset_session(chat2)
        get_default_tracker().reset_session(chat2)


def test_reloaded_page_card_keeps_tool_use_id(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "reloaded.txt"
    target.write_text("one\ntwo\n", encoding="utf-8")
    _mark_read(sid, target)

    results = _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_reload_1", name="file_edit", input={"path": "reloaded.txt", "old_str": "one", "new_str": "ONE"}),
        ToolUseBlock(tool_use_id="tu_reload_2", name="file_edit", input={"path": "reloaded.txt", "old_str": "two", "new_str": "TWO"}),
    ])
    stored_chat_parts = [
        {"type": "tool_use", "id": "tu_reload_1", "name": "file_edit", "input": {"path": "reloaded.txt"}},
        {"type": "tool_result", "tool_use_id": "tu_reload_1", "content": results[0].content, "is_error": False},
        {"type": "tool_use", "id": "tu_reload_2", "name": "file_edit", "input": {"path": "reloaded.txt"}},
        {"type": "tool_result", "tool_use_id": "tu_reload_2", "content": results[1].content, "is_error": False},
    ]

    preamble = _JS_DOM_PREAMBLE.replace("__REPO_ROOT__", json.dumps(str(REPO_ROOT)))
    script = preamble + f"\nconst STORED_PARTS = {json.dumps(stored_chat_parts)};\n" + r"""
test('reloaded tool-result blocks preserve tool_use_id on each card', async () => {
    const FDC = await import(modUrl('js/components/file-diff-card.js'));
    const TRC = await import(modUrl('js/components/tool-result-card.js'));

    // Mirror history-poller.js: mount from stored tool_use, resolve from stored tool_result.
    const reloadedDom = makeEl('div', { class: 'reloaded-chat' });
    for (const part of STORED_PARTS) {
        if (part.type === 'tool_use') {
            TRC.mountToolResultCard(reloadedDom, {
                toolUseId: part.id,
                toolName: part.name,
                toolInput: part.input,
            });
        } else if (part.type === 'tool_result') {
            TRC.resolveToolResultCard(reloadedDom, {
                toolUseId: part.tool_use_id,
                content: part.content,
                isError: !!part.is_error,
            });
        }
    }

    const bodies = [];
    for (const id of ['tu_reload_1', 'tu_reload_2']) {
        const card = reloadedDom.querySelector(`[data-tool-use-id="${id}"]`).querySelector('.file-diff-card');
        await FDC.applyRevertAction(card, 'commit', {
            fetch: async (_url, opts) => {
                bodies.push(JSON.parse(opts.body));
                return { ok: true, status: 200, json: async () => ({ ok: true, reverted: false, kind: 'no_history' }) };
            },
        });
    }
    assert.equal(bodies[0].tool_use_id, 'tu_reload_1');
    assert.equal(bodies[1].tool_use_id, 'tu_reload_2');
});
"""
    _run_node_mjs(tmp_path, "cardrevert_reload.mjs", script)


def test_created_file_then_edited_waits_for_edit_undo(tmp_path: Path, sid: str) -> None:
    created = tmp_path / "fresh.txt"
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_create", name="file_write", input={"path": "fresh.txt", "content": "first\n"}),
        ToolUseBlock(tool_use_id="tu_edit", name="file_edit", input={"path": "fresh.txt", "old_str": "first", "new_str": "second"}),
    ])
    assert created.read_text(encoding="utf-8") == "second\n"

    # Undo on the create card while the edit stands -> later_change_first.
    refused = revert_last(sid, "fresh.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_create")
    assert refused.reverted is False
    assert refused.kind == "later_change_first"
    assert refused.error == LATER_CHANGE_SENTENCE
    assert created.read_text(encoding="utf-8") == "second\n"

    # Undo the edit first -> restores created content; then undo create.
    u_edit = revert_last(sid, "fresh.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_edit")
    assert u_edit.reverted is True
    assert created.read_text(encoding="utf-8") == "first\n"

    u_create = revert_last(sid, "fresh.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_create")
    assert u_create.reverted is True
    assert get_default_edit_log().all_records_for_session(sid) == []


def test_deleted_file_card_undo_order(tmp_path: Path, sid: str) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("original\n", encoding="utf-8")
    _mark_read(sid, victim)

    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(tool_use_id="tu_edit_v", name="file_edit", input={"path": "victim.txt", "old_str": "original", "new_str": "edited"}),
        ToolUseBlock(tool_use_id="tu_del_v", name="file_delete", input={"path": "victim.txt"}),
    ])
    assert not victim.exists()

    # Undoing the earlier edit while the delete stands must say later_change_first, NOT recreate early.
    refused = revert_last(sid, "victim.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_edit_v")
    assert refused.reverted is False
    assert refused.kind == "later_change_first"
    assert refused.error == LATER_CHANGE_SENTENCE
    assert not victim.exists()

    # Undoing the delete recreates the file at its post-edit content, then undoing the edit restores original.
    u_del = revert_last(sid, "victim.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_del_v")
    assert u_del.reverted is True
    assert victim.read_text(encoding="utf-8") == "edited\n"

    u_edit = revert_last(sid, "victim.txt", str(tmp_path), str(tmp_path / "chats"), tool_use_id="tu_edit_v")
    assert u_edit.reverted is True
    assert victim.read_text(encoding="utf-8") == "original\n"


def test_addon_tool_without_tool_use_id_falls_back(tmp_path: Path, sid: str) -> None:
    class _AddonWriterTool(BaseTool):
        @property
        def name(self) -> str:
            return "addon_writer"

        def description(self) -> str:
            return "Add-on tool writing through staging without a tool_use_id."

        def input_schema(self) -> dict:
            return {"type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"}}}

        def stages_writes(self, params: dict) -> bool:
            return True

        def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
            return ValidationResult.ok()

        def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
            ctx.staging_area.set_session_context(ctx.session_id)
            ctx.staging_area.stage_write(params["path"], params["text"])
            return ToolResult(content="ok")

    # Also verify a bare staging double without set_tool_use_id never crashes ToolContext.
    bare_ctx = ToolContext(session_id=sid, agent_id="addon", working_dir=str(tmp_path), staging_area=object())
    assert bare_ctx.tool_use_id == ""

    area = StagingArea(tmp_path)
    ctx = ToolContext(session_id=sid, agent_id="addon", working_dir=str(tmp_path), staging_area=area)
    assert ctx.tool_use_id == ""
    addon_file = tmp_path / "addon.txt"
    addon_file.write_text("init\n", encoding="utf-8")
    res = _AddonWriterTool().execute({"path": str(addon_file), "text": "from-addon\n"}, ctx)
    assert not res.is_error
    area.commit()

    records = get_default_edit_log().all_records_for_session(sid)
    assert len(records) == 1 and records[0].tool_use_id == ""

    undone = revert_last(sid, "addon.txt", str(tmp_path), str(tmp_path / "chats"))
    assert undone.reverted is True
    assert addon_file.read_text(encoding="utf-8") == "init\n"


def test_phone_width_wraps_refusal_sentence(tmp_path: Path) -> None:
    css = (REPO_ROOT / "js" / "components" / "file-diff-card.css").read_text(encoding="utf-8")

    body_match = re.search(r"\.fdc-revert-block__body,\s*\.fdc-revert-error__body\s*\{([^}]*)\}", css)
    assert body_match, "fdc-revert-block__body rule must exist"
    assert "min-width: 0" in body_match.group(1), "flex body needs min-width: 0 to wrap at 390px phone width"

    copy_match = re.search(r"\.fdc-revert-block__copy,\s*\.fdc-revert-error__copy\s*\{([^}]*)\}", css)
    assert copy_match, "fdc-revert-block__copy rule must exist"
    copy_block = copy_match.group(1)
    assert "nowrap" not in copy_block
    assert "ellipsis" not in copy_block

    preamble = _JS_DOM_PREAMBLE.replace("__REPO_ROOT__", json.dumps(str(REPO_ROOT)))
    script = preamble + r"""
test('desktop and 390px phone share one wrapping refusal block markup', async () => {
    const reqMod = await import(modUrl('js/components/file-diff-card-revert-request.js'));
    assert.equal(typeof reqMod.fdcRenderRefusalBlockHtml, 'function');
    const html = reqMod.fdcRenderRefusalBlockHtml('Undo the later change to this file first.');
    assert.match(html, /class="fdc-revert-block(\s|")/);
    assert.match(html, /class="fdc-revert-block__body"/);
    assert.match(html, /class="fdc-revert-block__copy">Undo the later change to this file first\.<\/div>/);
    assert.equal(html.includes('nowrap'), false);
});
"""
    _run_node_mjs(tmp_path, "cardrevert_phone.mjs", script)


# ---------------------------------------------------------------------------
# Fix round 1 (R1, R2, R3): undone-id tombstones & shell tool_use_id
# ---------------------------------------------------------------------------


def _seed_legacy_idless_record(sid: str, rel_path: str, pre: str, post: str) -> None:
    log = get_default_edit_log()
    log.record(FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=sid,
        timestamp_iso="2026-11-18T00:00:00+00:00",
        path=rel_path,
        path_portable=True,
        origin_project=None,
        operation="edit",
        pre_content=pre,
        pre_content_hash=compute_content_hash(pre),
        post_content_hash=compute_content_hash(newline_view(post)),
        is_create=False,
        tool_use_id="",
    ))


def test_undone_id_never_falls_back(tmp_path: Path, sid: str) -> None:
    # 1. Shell change (v0 -> v1-shell), then card tu_edit (v1-shell -> v2-edit);
    #    Undo tu_edit twice -> second is no_history ("Already reverted.") and file stays v1-shell.
    f_shell = tmp_path / "shell_then_card.txt"
    f_shell.write_text("v0\n", encoding="utf-8")
    rec_shell = BashMutationRecorder(str(tmp_path), sid, edit_log=get_default_edit_log())
    rec_shell.capture_pre()
    f_shell.write_text("v1-shell\n", encoding="utf-8")
    assert rec_shell.commit_post() == 1

    _mark_read(sid, f_shell)
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_edit_after_shell",
            name="file_edit",
            input={"path": "shell_then_card.txt", "old_str": "v1-shell", "new_str": "v2-edit"},
        ),
    ])
    assert f_shell.read_text(encoding="utf-8") == "v2-edit\n"

    first = _post_revert({"session_id": sid, "path": "shell_then_card.txt", "tool_use_id": "tu_edit_after_shell"})
    assert first.status == 200 and first.body["reverted"] is True
    assert f_shell.read_text(encoding="utf-8") == "v1-shell\n"

    second = _post_revert({"session_id": sid, "path": "shell_then_card.txt", "tool_use_id": "tu_edit_after_shell"})
    assert second.status == 200
    assert second.body["reverted"] is False
    assert second.body["kind"] == "no_history"
    assert f_shell.read_text(encoding="utf-8") == "v1-shell\n"

    # Verify the card renders "Already reverted." for this exact response.
    preamble = _JS_DOM_PREAMBLE.replace("__REPO_ROOT__", json.dumps(str(REPO_ROOT)))
    ui_script = preamble + f"\nconst SECOND_BODY = {json.dumps(second.body)};\n" + r"""
test('card renders Already reverted. when undone id returns no_history', async () => {
    const FDC = await import(modUrl('js/components/file-diff-card.js'));
    const wrap = makeEl('div', {});
    wrap.innerHTML = FDC.renderHtml(makeEnvelope('shell_then_card.txt', 's1'));
    const card = wrap.querySelector('.file-diff-card');
    FDC.applyRevertAction(card, 'response', { response: SECOND_BODY });
    const footer = card.querySelector('.fdc-footer');
    assert.equal(footer.getAttribute('data-fdc-revert-state'), 'no-history');
    assert.match(footer.innerHTML, /Already reverted\./);
});
"""
    _run_node_mjs(tmp_path, "cardrevert_already_reverted.mjs", ui_script)

    # 2. Same with an older chat's id-less record (tool_use_id == "") as the newest:
    #    test both missing undone-ids disk file (live EditLog still knows) AND full restart reload.
    f_legacy = tmp_path / "legacy_then_card.txt"
    f_legacy.write_text("v1-legacy\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "legacy_then_card.txt", "v0\n", "v1-legacy\n")
    _mark_read(sid, f_legacy)
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_edit_after_legacy",
            name="file_edit",
            input={"path": "legacy_then_card.txt", "old_str": "v1-legacy", "new_str": "v2-edit"},
        ),
    ])

    u1 = _post_revert({"session_id": sid, "path": "legacy_then_card.txt", "tool_use_id": "tu_edit_after_legacy"})
    assert u1.status == 200 and u1.body["reverted"] is True
    assert f_legacy.read_text(encoding="utf-8") == "v1-legacy\n"

    # Simulate full server restart: persisted undone-ids record on disk still blocks fallback.
    log = get_default_edit_log()
    log._records.clear()
    log._loaded_sessions.clear()
    if hasattr(log, "_undone_ids"):
        log._undone_ids.clear()

    u2_restart = _post_revert({"session_id": sid, "path": "legacy_then_card.txt", "tool_use_id": "tu_edit_after_legacy"})
    assert u2_restart.status == 200 and u2_restart.body["reverted"] is False
    assert u2_restart.body["kind"] == "no_history"
    assert f_legacy.read_text(encoding="utf-8") == "v1-legacy\n"

    # Missing undone-ids file on disk while EditLog already saw the revert -> rebuilt empty from disk,
    # live EditLog still refuses the reverted id.
    for uf in (Path(_shared_state.state.relay_dir) / "edits").glob("*.undone"):
        uf.unlink()
    log._loaded_sessions.clear()
    log._records.clear()
    u3_missing_file = _post_revert({"session_id": sid, "path": "legacy_then_card.txt", "tool_use_id": "tu_edit_after_legacy"})
    assert u3_missing_file.status == 200 and u3_missing_file.body["reverted"] is False
    assert u3_missing_file.body["kind"] == "no_history"
    assert f_legacy.read_text(encoding="utf-8") == "v1-legacy\n"


def test_undone_ids_record_torn(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "torn_undone.txt"
    target.write_text("v1-legacy\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "torn_undone.txt", "v0\n", "v1-legacy\n")
    _mark_read(sid, target)
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_torn_1",
            name="file_edit",
            input={"path": "torn_undone.txt", "old_str": "v1-legacy", "new_str": "v2"},
        ),
    ])
    assert _post_revert({"session_id": sid, "path": "torn_undone.txt", "tool_use_id": "tu_torn_1"}).body["reverted"] is True

    # Write a torn/corrupt undone-ids sidecar on disk and simulate restart.
    edits_dir = Path(_shared_state.state.relay_dir) / "edits"
    undone_file = edits_dir / f"{sid}.undone"
    undone_file.write_text("{torn-json", encoding="utf-8")

    log = get_default_edit_log()
    log._records.clear()
    log._loaded_sessions.clear()
    if hasattr(log, "_undone_ids"):
        log._undone_ids.clear()
    if hasattr(log, "_undone_corrupt"):
        log._undone_corrupt.clear()

    # Torn undone record -> read as empty set, fail closed to not-found for that id!
    res = _post_revert({"session_id": sid, "path": "torn_undone.txt", "tool_use_id": "tu_torn_1"})
    assert res.status == 200
    assert res.body["reverted"] is False
    assert res.body["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1-legacy\n"
    assert log._undone_ids.get(sid) == set()


def test_undone_ids_many(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "many_undone.txt"
    target.write_text("v1-base\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "many_undone.txt", "v0\n", "v1-base\n")

    for i in range(15):
        _mark_read(sid, target)
        cur = target.read_text(encoding="utf-8").strip()
        nxt = f"step-{i}"
        _run_reply_blocks(tmp_path, sid, [
            ToolUseBlock(
                tool_use_id=f"tu_many_{i}",
                name="file_edit",
                input={"path": "many_undone.txt", "old_str": cur, "new_str": nxt},
            ),
        ])
        undone = _post_revert({"session_id": sid, "path": "many_undone.txt", "tool_use_id": f"tu_many_{i}"})
        assert undone.body["reverted"] is True

    log = get_default_edit_log()
    assert isinstance(log._undone_ids.get(sid), set)
    assert len(log._undone_ids[sid]) == 15
    assert target.read_text(encoding="utf-8") == "v1-base\n"

    for probe_id in ("tu_many_0", "tu_many_7", "tu_many_14"):
        again = _post_revert({"session_id": sid, "path": "many_undone.txt", "tool_use_id": probe_id})
        assert again.body["reverted"] is False and again.body["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1-base\n"


def test_undone_id_two_tabs(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "two_tabs.txt"
    target.write_text("v1-base\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "two_tabs.txt", "v0\n", "v1-base\n")
    _mark_read(sid, target)
    results = _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_shared_card",
            name="file_edit",
            input={"path": "two_tabs.txt", "old_str": "v1-base", "new_str": "v2-card"},
        ),
    ])

    # Tab A reverts tu_shared_card; Tab B still shows the card un-reverted and clicks Undo next.
    tab_a_resp = _post_revert({"session_id": sid, "path": "two_tabs.txt", "tool_use_id": "tu_shared_card"})
    assert tab_a_resp.status == 200 and tab_a_resp.body["kind"] == "reverted"
    assert target.read_text(encoding="utf-8") == "v1-base\n"

    tab_b_resp = _post_revert({"session_id": sid, "path": "two_tabs.txt", "tool_use_id": "tu_shared_card"})
    assert tab_b_resp.status == 200
    assert tab_b_resp.body["reverted"] is False
    assert tab_b_resp.body["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1-base\n"

    preamble = _JS_DOM_PREAMBLE.replace("__REPO_ROOT__", json.dumps(str(REPO_ROOT)))
    script = (
        preamble
        + f"\nconst ENVELOPE = {json.dumps(results[0].content)};\n"
        + f"const TAB_A_RESP = {json.dumps(tab_a_resp.body)};\n"
        + f"const TAB_B_RESP = {json.dumps(tab_b_resp.body)};\n"
        + r"""
test('two tabs mounted on the same card: first dims as reverted, second shows Already reverted.', async () => {
    const FDC = await import(modUrl('js/components/file-diff-card.js'));
    const TRC = await import(modUrl('js/components/tool-result-card.js'));

    const mountTab = () => {
        const stream = makeEl('div', { class: 'chat-stream' });
        TRC.mountToolResultCard(stream, { toolUseId: 'tu_shared_card', toolName: 'file_edit', toolInput: { path: 'two_tabs.txt' } });
        TRC.resolveToolResultCard(stream, { toolUseId: 'tu_shared_card', toolName: 'file_edit', content: ENVELOPE, isError: false });
        return stream.querySelector('[data-tool-use-id="tu_shared_card"]').querySelector('.file-diff-card');
    };

    const cardTabA = mountTab();
    const cardTabB = mountTab();

    await FDC.applyRevertAction(cardTabA, 'commit', {
        fetch: async () => ({ ok: true, status: 200, json: async () => TAB_A_RESP }),
    });
    assert.equal(cardTabA.getAttribute('data-fdc-state'), 'reverted');

    // Tab B's DOM is untouched until the user clicks Undo in Tab B.
    assert.equal(cardTabB.getAttribute('data-fdc-state'), null);
    await FDC.applyRevertAction(cardTabB, 'commit', {
        fetch: async () => ({ ok: true, status: 200, json: async () => TAB_B_RESP }),
    });
    const footerB = cardTabB.querySelector('.fdc-footer');
    assert.equal(footerB.getAttribute('data-fdc-revert-state'), 'no-history');
    assert.match(footerB.innerHTML, /Already reverted\./);
});
"""
    )
    _run_node_mjs(tmp_path, "cardrevert_two_tabs.mjs", script)


def test_undone_id_record_write_fails(tmp_path: Path, sid: str, monkeypatch) -> None:
    target = tmp_path / "undone_write_fail.txt"
    target.write_text("v1-base\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "undone_write_fail.txt", "v0\n", "v1-base\n")
    _mark_read(sid, target)
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_wfail",
            name="file_edit",
            input={"path": "undone_write_fail.txt", "old_str": "v1-base", "new_str": "v2-card"},
        ),
    ])

    log = get_default_edit_log()
    orig_atomic = log._atomic_write

    def _fail_undone(path: Path, payload: Any) -> None:
        if path.suffix == ".undone":
            raise OSError("simulated disk error persisting undone ids")
        orig_atomic(path, payload)

    monkeypatch.setattr(log, "_atomic_write", _fail_undone)

    # First Undo succeeds (the revert stands despite undone-ids write failure).
    first = _post_revert({"session_id": sid, "path": "undone_write_fail.txt", "tool_use_id": "tu_wfail"})
    assert first.status == 200 and first.body["reverted"] is True
    assert target.read_text(encoding="utf-8") == "v1-base\n"

    # Next Undo for tu_wfail is STILL refused from the live EditLog!
    second = _post_revert({"session_id": sid, "path": "undone_write_fail.txt", "tool_use_id": "tu_wfail"})
    assert second.status == 200
    assert second.body["reverted"] is False
    assert second.body["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1-base\n"


def test_shell_change_carries_its_id(tmp_path: Path, sid: str) -> None:
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_bash_stamp_1",
            name="bash",
            input={"command": "printf 'v1-from-bash\\n' > q.txt"},
        ),
    ])
    q_file = tmp_path / "q.txt"
    assert q_file.read_text(encoding="utf-8") == "v1-from-bash\n"

    records = get_default_edit_log().all_records_for_session(sid)
    assert len(records) == 1
    assert records[0].tool_use_id == "tu_bash_stamp_1"

    undone = _post_revert({"session_id": sid, "path": "q.txt", "tool_use_id": "tu_bash_stamp_1"})
    assert undone.status == 200 and undone.body["reverted"] is True
    assert q_file.read_text(encoding="utf-8") == ""

    second = _post_revert({"session_id": sid, "path": "q.txt", "tool_use_id": "tu_bash_stamp_1"})
    assert second.status == 200 and second.body["reverted"] is False
    assert second.body["kind"] == "no_history"


def test_cross_session_shell_record_untouched(tmp_path: Path, sid: str) -> None:
    other_sid = f"{sid}-other-shell"
    try:
        # 1. Active id in sid, id-less shell record as newest in other_sid -> other_sid untouched.
        shared1 = tmp_path / "xsession_active.txt"
        shared1.write_text("v0\n", encoding="utf-8")
        _mark_read(sid, shared1)
        _run_reply_blocks(tmp_path, sid, [
            ToolUseBlock(
                tool_use_id="tu_sess_a_active",
                name="file_edit",
                input={"path": "xsession_active.txt", "old_str": "v0", "new_str": "v1"},
            ),
        ])
        rec_b1 = BashMutationRecorder(str(tmp_path), other_sid, edit_log=get_default_edit_log())
        rec_b1.capture_pre()
        shared1.write_text("v2-shell\n", encoding="utf-8")
        assert rec_b1.commit_post() == 1

        r1 = _post_revert({"session_id": other_sid, "path": "xsession_active.txt", "tool_use_id": "tu_sess_a_active"})
        assert r1.status == 200 and r1.body["reverted"] is False
        assert r1.body["kind"] == "no_history"
        assert shared1.read_text(encoding="utf-8") == "v2-shell\n"

        # 2. Already-undone id in sid, id-less shell record as newest in other_sid -> other_sid untouched.
        shared2 = tmp_path / "xsession_undone.txt"
        shared2.write_text("v0\n", encoding="utf-8")
        _mark_read(sid, shared2)
        _run_reply_blocks(tmp_path, sid, [
            ToolUseBlock(
                tool_use_id="tu_sess_a_undone",
                name="file_edit",
                input={"path": "xsession_undone.txt", "old_str": "v0", "new_str": "v1"},
            ),
        ])
        assert _post_revert({"session_id": sid, "path": "xsession_undone.txt", "tool_use_id": "tu_sess_a_undone"}).body["reverted"] is True

        rec_b2 = BashMutationRecorder(str(tmp_path), other_sid, edit_log=get_default_edit_log())
        rec_b2.capture_pre()
        shared2.write_text("v2-shell\n", encoding="utf-8")
        assert rec_b2.commit_post() == 1

        r2 = _post_revert({"session_id": other_sid, "path": "xsession_undone.txt", "tool_use_id": "tu_sess_a_undone"})
        assert r2.status == 200 and r2.body["reverted"] is False
        assert r2.body["kind"] == "no_history"
        assert shared2.read_text(encoding="utf-8") == "v2-shell\n"
    finally:
        get_default_edit_log().reset_session(other_sid)
        get_default_tracker().reset_session(other_sid)



# ---------------------------------------------------------------------------
# Fix round 2 (S1, S2): a card the id-less fallback satisfied is remembered;
# the undone ids survive a failed save across a restart.
# ---------------------------------------------------------------------------


def _restart_edit_log(monkeypatch) -> EditLog:
    """A fresh process-level EditLog on the same storage dir (an IDE restart)."""
    import server.engine_rebuild.edit_log as edit_log_mod
    fresh = EditLog(get_default_edit_log()._storage_dir)
    monkeypatch.setattr(edit_log_mod, "_default_log", fresh)
    return fresh


class _IdlessAddonWriter(BaseTool):
    """An add-on tool that writes through staging and never sets a tool_use_id."""

    @property
    def name(self) -> str:
        return "addon_writer_r2"

    def description(self) -> str:
        return "Add-on writer without a tool_use_id."

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"}}}

    def stages_writes(self, params: dict) -> bool:
        return True

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        ctx.staging_area.set_session_context(ctx.session_id)
        ctx.staging_area.stage_write(params["path"], params["text"])
        return ToolResult(content="ok")


def _undo(sid: str, rel: str, tool_use_id: str | None) -> dict:
    payload = {"session_id": sid, "path": rel}
    if tool_use_id is not None:
        payload["tool_use_id"] = tool_use_id
    resp = _post_revert(payload)
    return {"status": resp.status, **resp.body}


def test_fallback_undo_remembers_the_card(tmp_path: Path, sid: str, monkeypatch) -> None:
    # An older chat: two id-less records on one file (v0 -> v1 -> v2).
    target = tmp_path / "old_chat.txt"
    target.write_text("v2\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "old_chat.txt", "v0\n", "v1\n")
    _seed_legacy_idless_record(sid, "old_chat.txt", "v1\n", "v2\n")

    # The revert fails (the file changed outside) -> nothing remembered, the card can try again.
    target.write_text("outside\n", encoding="utf-8")
    failed = _undo(sid, "old_chat.txt", "tu_old_B")
    assert failed["reverted"] is False and failed["kind"] == "hash_mismatch"
    assert "tu_old_B" not in get_default_edit_log()._undone_ids.get(sid, set())
    target.write_text("v2\n", encoding="utf-8")

    first = _undo(sid, "old_chat.txt", "tu_old_B")
    assert first["reverted"] is True
    assert target.read_text(encoding="utf-8") == "v1\n"

    # The same card again (a reload, a second tab) -> "Already reverted.", the file keeps v1.
    again = _undo(sid, "old_chat.txt", "tu_old_B")
    assert again["status"] == 200 and again["reverted"] is False and again["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1\n"

    # After an IDE restart -> the same.
    _restart_edit_log(monkeypatch)
    after_restart = _undo(sid, "old_chat.txt", "tu_old_B")
    assert after_restart["reverted"] is False and after_restart["kind"] == "no_history"
    assert target.read_text(encoding="utf-8") == "v1\n"

    # The agent's own revert (no requested id) still reaches the earlier change.
    agent = _undo(sid, "old_chat.txt", None)
    assert agent["reverted"] is True
    assert target.read_text(encoding="utf-8") == "v0\n"

    # An add-on tool's id-less writes in a new chat: the same card twice undoes one change.
    new_chat = f"{sid}-addon"
    try:
        addon_file = tmp_path / "addon_r2.txt"
        addon_file.write_text("init\n", encoding="utf-8")
        for text in ("a1\n", "a2\n"):
            area = StagingArea(tmp_path)
            ctx = ToolContext(session_id=new_chat, agent_id="addon", working_dir=str(tmp_path), staging_area=area)
            assert not _IdlessAddonWriter().execute({"path": str(addon_file), "text": text}, ctx).is_error
            area.commit()
        assert addon_file.read_text(encoding="utf-8") == "a2\n"
        assert _undo(new_chat, "addon_r2.txt", "tu_addon_card")["reverted"] is True
        assert addon_file.read_text(encoding="utf-8") == "a1\n"
        twice = _undo(new_chat, "addon_r2.txt", "tu_addon_card")
        assert twice["reverted"] is False and twice["kind"] == "no_history"
        assert addon_file.read_text(encoding="utf-8") == "a1\n"
    finally:
        get_default_edit_log().reset_session(new_chat)
        get_default_tracker().reset_session(new_chat)


def test_undone_write_fails_then_restart(tmp_path: Path, sid: str, monkeypatch) -> None:
    target = tmp_path / "undone_fail_restart.txt"
    target.write_text("v1-base\n", encoding="utf-8")
    _seed_legacy_idless_record(sid, "undone_fail_restart.txt", "v0\n", "v1-base\n")
    _mark_read(sid, target)
    _run_reply_blocks(tmp_path, sid, [
        ToolUseBlock(
            tool_use_id="tu_s2_card",
            name="file_edit",
            input={"path": "undone_fail_restart.txt", "old_str": "v1-base", "new_str": "v2-card"},
        ),
    ])

    log = get_default_edit_log()
    orig_atomic = log._atomic_write

    def _fail_undone(path: Path, payload: Any) -> None:
        if path.suffix == ".undone":
            raise OSError("simulated disk error persisting undone ids")
        orig_atomic(path, payload)

    monkeypatch.setattr(log, "_atomic_write", _fail_undone)
    first = _undo(sid, "undone_fail_restart.txt", "tu_s2_card")
    assert first["reverted"] is True
    assert target.read_text(encoding="utf-8") == "v1-base\n"

    # The IDE restarts (the disk is fine again); the same card -> refused, never the earlier change.
    _restart_edit_log(monkeypatch)
    again = _undo(sid, "undone_fail_restart.txt", "tu_s2_card")
    assert again["reverted"] is False
    assert again["kind"] in ("no_history", "hash_mismatch")
    assert target.read_text(encoding="utf-8") == "v1-base\n"
