"""T1-c conformance tripwires (Task 5): static grep-gate tests that make the
confinement chokepoint STRUCTURAL. They assert -- at the source-text level --
that the gate is wired at every seam and that no future refactor can silently
route around it. Tier-B (static-text) by design: these are drift guards, not
behavioral tests (the behavior is covered by the sibling gate/reach/do-time
suites).
"""
import pytest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SRV = _ROOT / "server" / "engine_rebuild"


def _src(rel: str) -> str:
    return (_SRV / rel).read_text(encoding="utf-8")


# 1. Classify-time gate consult wired in dispatcher Stage 2, in the right order.

def test_dispatcher_stage2_contains_gate_consult_in_order():
    s = _src("tool_dispatcher.py")
    assert "from server.engine_rebuild.confinement.gate import enforce" in s
    assert "resolve_effects(tool_use.name, params" in s
    # Anchor on the actual CALL sites (not the docstring pipeline summary).
    i_check = s.index("pre_yolo = permission_engine.check_permission(")
    i_gate = s.index("gated = _confinement_enforce(")
    i_yolo = s.index("decision = permission_engine.apply_yolo(")
    i_exec = s.index("asyncio.to_thread(tool.execute,")
    assert i_check < i_gate < i_yolo < i_exec, (
        "Stage 2 order broke: classify -> gate -> yolo -> execute must hold"
    )


# 2. Staging commit contains BOTH the P4 snapshot hook AND the do-time gate.

def test_staging_commit_contains_snapshot_and_dotime_gate():
    s = _src("staging.py")
    # Slice to the commit() body so ordering compares CALL sites, not the
    # module-level helper definitions of the same names near the top of the file.
    body = s[s.index("def commit(self)"):s.index("def rollback(self)")]
    assert "check_staged_ops_for_secrets(self._ops)" in body, "do-time gate consult missing"
    assert "_get_shadow_store()" in body and ".capture(" in body, "P4 snapshot hook missing"
    # do-time gate must run BEFORE the snapshot capture (which is post-Phase-1).
    assert body.index("check_staged_ops_for_secrets") < body.index("_get_shadow_store()"), (
        "do-time secret gate must precede the shadow-snapshot capture in commit()"
    )


# 3. web_fetch consults egress at BOTH hops (initial fetch + per-redirect).

def test_web_fetch_egress_consult_at_both_hops():
    s = _src("tools/web_fetch.py")
    assert s.count("_egress_refusal(") >= 2, (
        "web_fetch must consult egress at the initial fetch AND per redirect hop"
    )


# 4. All FIVE subprocess spawn sites scrub the child env (rider 7 drift guard).
# toolsfirst S3 (2026-12-02) added the background start in bash and PowerShell:
# each of those two files now spawns twice (foreground run, background start).

@pytest.mark.gate
def test_all_spawn_sites_scrub_child_env():
    needle = "env=scrubbed_child_env()"
    spawn_files = ("tools/bash_tool.py", "tools/powershell_tool.py", "tools/repl_tool.py")
    per_file = {"tools/bash_tool.py": 2, "tools/powershell_tool.py": 2, "tools/repl_tool.py": 1}
    for f in spawn_files:
        assert _src(f).count(needle) == per_file[f], (
            f"{f} has {_src(f).count(needle)} scrubbed spawn sites, expected {per_file[f]}")
    total = sum(_src(str(p.relative_to(_SRV))).count(needle)
                for p in (_SRV / "tools").glob("*.py"))
    assert total == 5, (
        f"expected exactly 5 scrubbed spawn sites, found {total}; a 6th spawn site "
        "must ALSO scrub its env (update this drift guard deliberately)"
    )


# 5. _validate_path checks secrets ABOVE the read-liberal out-of-root return.

def test_validate_path_secret_check_above_read_liberal():
    s = _src("permission_engine.py")
    i_secret = s.index("if is_secret_path(resolved):")
    i_liberal = s.index("read-liberal; egress-contained")
    assert i_secret < i_liberal, (
        "the secret hard-deny must fall-through-dominate: it must sit ABOVE the "
        "out-of-root read-liberal SAFE_AUTO return"
    )


# 6. Single-executor invariant: the gate precedes the ONLY tool.execute call.

def test_dispatcher_has_single_gated_executor():
    """AST-based (T1-c CQ finding 1): the original string count matched ONLY the
    module docstring ("tool.execute(params, ctx)") -- the real call site is
    ``asyncio.to_thread(tool.execute, ...)``, which the substring never hit, so
    the tripwire was vacuous (a second executor via the same idiom would have
    passed green). The AST sees code only: docstrings can't satisfy it and
    docstring rewording can't break it."""
    import ast

    tree = ast.parse(_src("tool_dispatcher.py"))
    direct_exec_calls = []      # <obj>.execute(...) invoked directly
    threaded_exec_refs = []     # asyncio.to_thread(<obj>.execute, ...)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "execute":
            direct_exec_calls.append(node)
        if (isinstance(func, ast.Attribute) and func.attr == "to_thread"
                and node.args
                and isinstance(node.args[0], ast.Attribute)
                and node.args[0].attr == "execute"):
            threaded_exec_refs.append(node)
    assert len(direct_exec_calls) == 0, (
        "a DIRECT .execute(...) call appeared in the dispatcher -- every tool "
        "execution must route through the single gated asyncio.to_thread site"
    )
    assert len(threaded_exec_refs) == 1, (
        "expected exactly one asyncio.to_thread(<tool>.execute, ...) site -- a "
        "WRITE/EXECUTE tool could route around the Stage 2 gate; keep "
        "dispatch_tool_use the sole executor"
    )
