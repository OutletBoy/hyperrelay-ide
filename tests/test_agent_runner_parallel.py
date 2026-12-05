"""T3 -- agent_runner parallel batches: INV-2/3/5/6 runner-level contracts.

Governing spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md.
- INV-2: canonical-order emission + history regardless of completion order.
- INV-3: parallel_tool_execution flag OFF (or registry absent) reproduces the
  serial dispatch->process sequence; flag ON produces IDENTICAL persisted
  messages (the sec-7 attestation core at the runner level).
- INV-5: an ASK_USER member of a parallel batch pauses per-tool in canonical
  order; auto-executed siblings' results are PRESERVED, never recomputed.
- INV-6: concurrent real file_reads all land in ctx.recently_read_paths.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from unittest import mock

import server.engine_rebuild.agent_runner as _agent_runner_module
from server.engine_rebuild import approval_broker
from server.engine_rebuild.agent_runner import run_agent_session
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.stream_events import (
    ApprovalRequestEvent, ToolUseBlock, TurnComplete, TurnResult,
)
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import (
    DispatchLogEntry, ToolResultBlock, dispatch_tool_use,
)
from server.engine_rebuild.tools.file_read import FileReadTool
from server.engine_rebuild.workload import WorkloadKind

PARALLEL_FLAG = "parallel_tool_execution"


# -- Fixtures ------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _StubLoopConfig:
    messages: tuple[dict, ...] = ()


def _turn_complete(stop_reason: str = "tool_use") -> TurnComplete:
    return TurnComplete(result=TurnResult(
        response_text="", thinking_text="", tool_calls=(),
        input_tokens=0, output_tokens=0, stop_reason=stop_reason,
        workload_kind=WorkloadKind.INTERACTIVE,
    ))


def _patch_agent_loop(events_per_call: list[list[Any]], seen_configs: list | None = None):
    call_idx = {"i": 0}

    async def _fake(config) -> AsyncGenerator[Any, None]:
        if seen_configs is not None:
            seen_configs.append(config)
        idx = min(call_idx["i"], len(events_per_call) - 1)
        call_idx["i"] += 1
        for ev in events_per_call[idx]:
            yield ev

    return mock.patch.object(_agent_runner_module, "run_agent_loop", _fake)


class _SafeTool(BaseTool):
    """Double-gate-safe (parallel-admissible) tool double."""

    def __init__(self, name: str, ro: bool = True, cs: bool = True):
        self._name, self._ro, self._cs = name, ro, cs

    @property
    def name(self) -> str:
        return self._name

    def description(self) -> str:
        return "double"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        return ToolResult(content=f"exec:{self._name}")

    def is_read_only(self, params: dict) -> bool:
        return self._ro

    def is_concurrency_safe(self, params: dict) -> bool:
        return self._cs


def _registry(*names_flags) -> dict[str, BaseTool]:
    reg: dict[str, BaseTool] = {}
    for spec in names_flags:
        if isinstance(spec, str):
            reg[spec] = _SafeTool(spec)
        else:
            name, ro, cs = spec
            reg[name] = _SafeTool(name, ro=ro, cs=cs)
    return reg


def _ctx(flag: bool, session_id: str = "t3-session") -> ToolContext:
    return ToolContext(
        session_id=session_id, agent_id="t3-agent", working_dir=".",
        enabled_features=frozenset({PARALLEL_FLAG}) if flag else frozenset(),
    )


class _FakeDispatcher:
    """Recording fake dispatcher: per-tool delays, call counts, active overlap,
    optional one-shot ASK_USER for a target tool_use_id."""

    def __init__(self, delays: dict[str, float] | None = None,
                 ask_user_first: str | None = None):
        self.delays = delays or {}
        self.ask_user_first = ask_user_first
        self.calls: list[str] = []
        self.active: set[str] = set()
        self.overlapped_with_mutator = False

    async def __call__(self, tu: ToolUseBlock, ctx: ToolContext, *,
                       approved_ids=None, turn_budget=None):
        self.calls.append(tu.tool_use_id)
        first_call = self.calls.count(tu.tool_use_id) == 1
        if self.ask_user_first == tu.tool_use_id and first_call \
                and (approved_ids is None or tu.tool_use_id not in approved_ids):
            block = ToolResultBlock(tool_use_id=tu.tool_use_id,
                                    content="needs approval", is_error=True)
            log = DispatchLogEntry(tool_name=tu.name, duration_ms=0.1,
                                   is_error=True, content_size=14,
                                   error_reason="permission_ask_user")
            return block, log
        self.active.add(tu.tool_use_id)
        if any(a.startswith("mut_") for a in self.active) and len(self.active) > 1:
            self.overlapped_with_mutator = True
        try:
            await asyncio.sleep(self.delays.get(tu.tool_use_id, 0.0))
        finally:
            self.active.discard(tu.tool_use_id)
        block = ToolResultBlock(tool_use_id=tu.tool_use_id,
                                content=f"result:{tu.tool_use_id}", is_error=False)
        log = DispatchLogEntry(tool_name=tu.name, duration_ms=1.0,
                               is_error=False, content_size=len(block.content))
        return block, log


def _script(blocks: list[ToolUseBlock]) -> list[list[Any]]:
    return [[*blocks, _turn_complete("tool_use")], [_turn_complete("end_turn")]]


async def _drain(gen: AsyncGenerator, session_id: str | None = None) -> list[Any]:
    out: list[Any] = []
    async for ev in gen:
        out.append(ev)
        if session_id and isinstance(ev, ApprovalRequestEvent):
            approval_broker.resolve_decision(session_id, {"action": "accept"})
    return out


def _tu(name: str, i: int) -> ToolUseBlock:
    return ToolUseBlock(tool_use_id=f"tu_{name}_{i}", name=name, input={})


# -- INV-3: flag off == serial; flag on == identical messages -------------------

def test_flag_off_dispatches_serially_in_block_order():
    blocks = [_tu("alpha", 0), _tu("beta", 1)]
    fake = _FakeDispatcher()
    seen: list = []

    async def _go():
        with _patch_agent_loop(_script(blocks), seen):
            return await _drain(run_agent_session(
                _StubLoopConfig(), _ctx(flag=False), fake,
                registry=_registry("alpha", "beta"),
            ))

    events = asyncio.run(_go())
    assert fake.calls == ["tu_alpha_0", "tu_beta_1"]
    results = [e for e in events if isinstance(e, ToolResultBlock)]
    assert [r.tool_use_id for r in results] == ["tu_alpha_0", "tu_beta_1"]


def _run_parity(flag: bool) -> tuple[list, list]:
    blocks = [_tu("alpha", 0), _tu("beta", 1), _tu("gamma", 2)]
    # Reversed delays: first block completes LAST under parallelism.
    delays = {"tu_alpha_0": 0.06, "tu_beta_1": 0.03, "tu_gamma_2": 0.0}
    fake = _FakeDispatcher(delays=delays)
    seen: list = []

    async def _go():
        with _patch_agent_loop(_script(blocks), seen):
            return await _drain(run_agent_session(
                _StubLoopConfig(), _ctx(flag=flag), fake,
                registry=_registry("alpha", "beta", "gamma"),
            ))

    events = asyncio.run(_go())
    results = [e for e in events if isinstance(e, ToolResultBlock)]
    messages = list(seen[1].messages)  # config the SECOND loop call received
    return results, messages


def test_flag_on_and_off_produce_identical_history_and_emission():
    """The sec-7 attestation core: flag flips nothing observable."""
    results_off, messages_off = _run_parity(flag=False)
    results_on, messages_on = _run_parity(flag=True)
    assert [r.tool_use_id for r in results_on] == [r.tool_use_id for r in results_off]
    assert [r.content for r in results_on] == [r.content for r in results_off]
    assert json.dumps(messages_on, sort_keys=True) == json.dumps(messages_off, sort_keys=True)
    # And the history is well-formed: assistant tool_use turn then user tool_results.
    assert messages_on[-2]["role"] == "assistant"
    assert [b["id"] for b in messages_on[-2]["content"] if b["type"] == "tool_use"] == \
        ["tu_alpha_0", "tu_beta_1", "tu_gamma_2"]
    assert messages_on[-1]["role"] == "user"
    assert [b["tool_use_id"] for b in messages_on[-1]["content"]] == \
        ["tu_alpha_0", "tu_beta_1", "tu_gamma_2"]


def test_parallel_batch_actually_overlaps_and_emits_canonically():
    blocks = [_tu("alpha", 0), _tu("beta", 1), _tu("gamma", 2)]
    delays = {b.tool_use_id: 0.15 for b in blocks}
    fake = _FakeDispatcher(delays=delays)

    async def _go():
        with _patch_agent_loop(_script(blocks)):
            return await _drain(run_agent_session(
                _StubLoopConfig(), _ctx(flag=True), fake,
                registry=_registry("alpha", "beta", "gamma"),
            ))

    start = time.perf_counter()
    events = asyncio.run(_go())
    wall = time.perf_counter() - start
    assert wall < 0.35, f"serial would be ~0.45s; got {wall:.3f}s"
    results = [e for e in events if isinstance(e, ToolResultBlock)]
    assert [r.tool_use_id for r in results] == [b.tool_use_id for b in blocks]


# -- INV-5: ASK_USER inside a parallel batch ------------------------------------

def test_ask_user_inside_batch_pauses_and_preserves_siblings():
    session = "t3-askuser-session"
    blocks = [_tu("alpha", 0), _tu("beta", 1), _tu("gamma", 2)]
    fake = _FakeDispatcher(ask_user_first="tu_beta_1")
    seen: list = []

    async def _go():
        with _patch_agent_loop(_script(blocks), seen):
            return await _drain(run_agent_session(
                _StubLoopConfig(), _ctx(flag=True, session_id=session), fake,
                registry=_registry("alpha", "beta", "gamma"),
            ), session_id=session)

    events = asyncio.run(_go())
    # Siblings dispatched exactly once; the carded tool exactly twice.
    assert fake.calls.count("tu_alpha_0") == 1
    assert fake.calls.count("tu_gamma_2") == 1
    assert fake.calls.count("tu_beta_1") == 2
    # An approval card was surfaced for the carded tool only.
    cards = [e for e in events if isinstance(e, ApprovalRequestEvent)]
    assert [c.tool_use_id for c in cards] == ["tu_beta_1"]
    # Canonical emission incl. the post-approval executed result.
    results = [e for e in events if isinstance(e, ToolResultBlock)]
    assert [r.tool_use_id for r in results] == [b.tool_use_id for b in blocks]
    assert results[1].content == "result:tu_beta_1" and not results[1].is_error
    # History carries all three results in canonical order.
    user_turn = list(seen[1].messages)[-1]
    assert [b["tool_use_id"] for b in user_turn["content"]] == \
        [b_.tool_use_id for b_ in blocks]


# -- Partition wiring: a mutator between safe tools never co-runs ---------------

def test_mutator_runs_solo_between_parallel_batches():
    blocks = [_tu("alpha", 0), _tu("mut", 1), _tu("beta", 2)]
    delays = {b.tool_use_id: 0.05 for b in blocks}
    fake = _FakeDispatcher(delays=delays)
    reg = _registry("alpha", "beta", ("mut", False, True))  # cs=True, ro=False (INV-1)

    async def _go():
        with _patch_agent_loop(_script([blocks[0], blocks[1], blocks[2]])):
            return await _drain(run_agent_session(
                _StubLoopConfig(), _ctx(flag=True), fake, registry=reg,
            ))

    # Rename the mutator's id so the fake's overlap detector keys on it.
    blocks[1] = ToolUseBlock(tool_use_id="mut_1", name="mut", input={})

    events = asyncio.run(_go())
    assert not fake.overlapped_with_mutator
    results = [e for e in events if isinstance(e, ToolResultBlock)]
    assert [r.tool_use_id for r in results] == [b.tool_use_id for b in blocks]


# -- INV-6: concurrent REAL file reads all record their paths -------------------

def test_concurrent_real_file_reads_all_land_in_recently_read_paths(tmp_path: Path):
    files = []
    for i in range(3):
        p = tmp_path / f"f{i}.txt"
        p.write_text(f"content-{i}", encoding="utf-8")
        files.append(p)

    tool = FileReadTool()
    registry = {tool.name: tool}
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(tmp_path), yolo_mode=True,
        allowed_tool_ids=frozenset({tool.name}),
    ))
    dispatcher = functools.partial(
        dispatch_tool_use, registry=registry, permission_engine=perm, storage=None,
    )
    # ToolContext.__post_init__ wires recently_read_paths to the process-scoped
    # SessionReadTracker via a session proxy -- assert THROUGH the proxy (its
    # __contains__ queries the lock-guarded tracker), with a unique session id
    # so cross-test state can't leak in.
    session = f"t3-inv6-{time.perf_counter_ns()}"
    ctx = ToolContext(session_id=session, agent_id="t3", working_dir=str(tmp_path),
                      enabled_features=frozenset({PARALLEL_FLAG}))
    blocks = [
        ToolUseBlock(tool_use_id=f"tu_read_{i}", name=tool.name,
                     input={"path": str(p)})
        for i, p in enumerate(files)
    ]

    async def _go():
        with _patch_agent_loop(_script(blocks)):
            return await _drain(run_agent_session(
                _StubLoopConfig(), ctx, dispatcher, registry=registry,
            ))

    events = asyncio.run(_go())
    results = [e for e in events if isinstance(e, ToolResultBlock)]
    assert [r.is_error for r in results] == [False, False, False]
    for p in files:
        assert str(p.absolute()) in ctx.recently_read_paths


# -- N1 regression: aggregate-budget spillover must be canonical-order ----------

class _SizedTool(BaseTool):
    """Real 5K-body tool with an in-thread delay to force completion reorder."""

    def __init__(self, name: str, letter: str, delay: float):
        self._name, self._letter, self._delay = name, letter, delay

    @property
    def name(self) -> str:
        return self._name

    def description(self) -> str:
        return "sized double"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        time.sleep(self._delay)  # runs on the to_thread worker: real reorder
        return ToolResult(content=self._letter * 5_000)

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return True


def _run_budget_parity(flag: bool, tmp_path, monkeypatch) -> list:
    """End-to-end through the REAL dispatcher: 3x5K read-only tools, an 8K turn
    budget, completion order reversed vs canonical. Returns the messages the
    second loop call received (the persisted-history view)."""
    monkeypatch.setenv("HYPERRELAY_TURN_RESULT_BUDGET", "8000")
    import functools
    from server.engine_rebuild.tool_result_storage import ToolResultStorage

    tools = [_SizedTool("sized_a", "A", 0.12), _SizedTool("sized_b", "B", 0.06),
             _SizedTool("sized_c", "C", 0.0)]
    registry = {t.name: t for t in tools}
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(tmp_path), yolo_mode=True,
        allowed_tool_ids=frozenset(registry.keys()),
    ))
    storage = ToolResultStorage(tmp_path / f"store_{flag}")
    dispatcher = functools.partial(
        dispatch_tool_use, registry=registry, permission_engine=perm,
        storage=storage,
    )
    ctx = ToolContext(
        session_id=f"n1-{flag}-{time.perf_counter_ns()}", agent_id="n1",
        working_dir=str(tmp_path),
        enabled_features=frozenset({PARALLEL_FLAG}) if flag else frozenset(),
    )
    blocks = [ToolUseBlock(tool_use_id=f"tu_{t.name}", name=t.name, input={})
              for t in tools]
    seen: list = []

    async def _go():
        with _patch_agent_loop(_script(blocks), seen):
            return await _drain(run_agent_session(
                _StubLoopConfig(), ctx, dispatcher, registry=registry,
                storage=storage,
            ))

    asyncio.run(_go())
    return list(seen[1].messages)


def test_budget_spillover_parity_with_offloading_members(tmp_path, monkeypatch):
    """CQ-N1 regression (2026-07-04 reviews): when the AGGREGATE turn budget --
    not the individual threshold -- forces spillover inside a parallel batch,
    WHICH member offloads must be canonical-order deterministic, so persisted
    history stays byte-identical flag-on vs flag-off (spec sec-7 / INV-3/INV-4).
    """
    messages_off = _run_budget_parity(False, tmp_path, monkeypatch)
    messages_on = _run_budget_parity(True, tmp_path, monkeypatch)

    def _user_contents(msgs):
        return [b["content"] for b in msgs[-1]["content"]]

    # Guard against a vacuous pass: the serial run MUST have spilled exactly
    # the canonical members (first 5K inline under 8K; the next two offload).
    off_contents = _user_contents(messages_off)
    assert "A" * 100 in off_contents[0]
    assert "external result store" in off_contents[1]
    assert "external result store" in off_contents[2]

    # The parity core: identical persisted history, offloading case included.
    assert json.dumps(messages_on, sort_keys=True) == \
        json.dumps(messages_off, sort_keys=True)


# -- sec-7 five-provider attestation --------------------------------------------

def test_five_provider_attestation_on_parallel_fixture():
    """Spec sec-7(c): the parallel-produced canonical ledger projects
    IDENTICALLY to the serial one through every provider family's history
    translator, with full tool_use/tool_result pairing and zero drops.

    Provider map (verified at source):
      - Anthropic: canonical passthrough (anthropic_stream.py builds
        params["messages"] = list(context.messages)).
      - OpenAI / DeepSeek / xAI: shared openai_compat_history.translate_messages
        (deepseek_stream.py:35-36 / xai_stream.py:37-38 import it).
      - Google Gemini (+ Vertex transport): google_stream._translate_messages
        with the name-indexed function_response projection that DROPS an
        unpaired tool_result -- zero drops is the assertion that matters.
    """
    _, messages_off = _run_parity(flag=False)
    _, messages_on = _run_parity(flag=True)

    # (a) Anthropic: the canonical ledger IS the wire shape.
    assert messages_on == messages_off

    # Pairing well-formedness every provider requires: each assistant turn's
    # tool_use ids answered, in order, by the NEXT user turn's tool_results.
    for i, m in enumerate(messages_on):
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            ids = [b["id"] for b in m["content"] if b.get("type") == "tool_use"]
            if ids:
                nxt = messages_on[i + 1]
                assert nxt.get("role") == "user"
                answered = [b["tool_use_id"] for b in nxt["content"]
                            if b.get("type") == "tool_result"]
                assert answered == ids

    # (b) OpenAI-compat family (OpenAI / DeepSeek / xAI).
    from server.engine_rebuild.openai_compat_history import translate_messages
    on_oc = translate_messages((), tuple(messages_on))
    off_oc = translate_messages((), tuple(messages_off))
    assert on_oc == off_oc
    tool_rows = [r for r in on_oc if r.get("role") == "tool"]
    assert len(tool_rows) == 3, "one role=tool row per tool_result; none dropped"

    # (c) Google Gemini: function_call/function_response projection.
    from server.engine_rebuild import google_stream as gs
    on_g = gs._translate_messages(tuple(messages_on))
    off_g = gs._translate_messages(tuple(messages_off))
    assert repr(on_g) == repr(off_g)
    fr_count = sum(
        1
        for content in on_g
        for part in (content.parts or [])
        if getattr(part, "function_response", None) is not None
    )
    assert fr_count == 3, "every tool_result projected; the drop path never fired"


def test_five_provider_attestation_with_offloading_members(tmp_path, monkeypatch):
    """Helper completeness fold (2026-07-04 re-verify): the sec-7 projection
    check repeated on a ledger whose parallel batch actually OFFLOADED members
    (the CQ-N1 harness). Placeholder-bearing tool_results must project through
    every provider translator identically flag-on/off, with zero drops."""
    messages_off = _run_budget_parity(False, tmp_path, monkeypatch)
    messages_on = _run_budget_parity(True, tmp_path, monkeypatch)
    assert messages_on == messages_off  # Anthropic passthrough

    from server.engine_rebuild.openai_compat_history import translate_messages
    on_oc = translate_messages((), tuple(messages_on))
    assert on_oc == translate_messages((), tuple(messages_off))
    assert len([r for r in on_oc if r.get("role") == "tool"]) == 3

    from server.engine_rebuild import google_stream as gs
    on_g = gs._translate_messages(tuple(messages_on))
    assert repr(on_g) == repr(gs._translate_messages(tuple(messages_off)))
    fr = sum(1 for c in on_g for p in (c.parts or [])
             if getattr(p, "function_response", None) is not None)
    assert fr == 3, "offloaded placeholders are structurally-normal tool_results; none dropped"


# -- Interrupt: cancelling mid-gather is clean and prompt -----------------------

def test_cancel_mid_gather_is_clean_and_prompt():
    blocks = [_tu("alpha", 0), _tu("beta", 1)]
    fake = _FakeDispatcher(delays={b.tool_use_id: 0.5 for b in blocks})

    async def _go():
        with _patch_agent_loop(_script(blocks)):
            gen = run_agent_session(
                _StubLoopConfig(), _ctx(flag=True), fake,
                registry=_registry("alpha", "beta"),
            )
            task = asyncio.ensure_future(_drain(gen))
            await asyncio.sleep(0.1)   # inside the gather by now
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    start = time.perf_counter()
    asyncio.run(_go())
    wall = time.perf_counter() - start
    assert wall < 0.45, f"cancellation should not wait out the 0.5s sleeps; got {wall:.3f}s"
