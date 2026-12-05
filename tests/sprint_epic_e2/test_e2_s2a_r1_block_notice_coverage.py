"""e2-s2a-R1 defect C -- every refusal is a DELIBERATE decision about whether the
user is told (ADR-072(c) at refusal-site altitude).

THE DEFECT THIS FILE CLOSES, and why its shape matters more than its size. The
smoke ran one action that produced TWO blocks and ONE notice card: the
confinement gate explained its refusal, and ``permission_engine``'s file-tool
floor -- the same protections, reached through ``file_read``/``file_write``
instead of through a shell -- refused in silence. The module contained zero
``safety_notice`` references.

The CAUSE was an enumeration. Three emit sites were added, one per class the
plan's file map happened to list, and a fourth class nobody had listed was
therefore never seen. So a fifth enumerated emit site would be the same mistake
with a longer list: **absence is what an enumeration cannot see.**

WHAT THIS TEST DOES INSTEAD. It derives the roster of refusal sites AT TEST TIME
by walking every module under ``server/engine_rebuild/`` for a
``PermissionDecision(tier=PermissionTier.BLOCK, ...)`` construction, and requires
each one to be COVERED in exactly one of three ways -- failing BY NAME, with
module, function and line, on any site that is covered in none of them:

  (a) IT EMITS -- a ``_notice(...)`` call stands earlier in the same statement
      body. This is the gate's shipped shape, and it is checked structurally
      rather than by grepping the file, so an emit somewhere else in the module
      does not launder an un-emitting branch.

  (b) IT DECLARES A TOGGLE -- the construction passes ``notice_id=``. These are
      the DEFERRED SET: protections whose switch the Security tab has not built
      yet, deliberately unregistered so they surface nothing rather than a
      pointer at a control that does not exist (see ``safety_notice``'s module
      docstring). The field is the declaration; the registry decides.

  (c) IT IS EXEMPT, IN WRITING -- the construction carries the
      ``SAFETY-NOTICE-EXEMPT:`` marker with a reason. The marker constant is
      IMPORTED from ``safety_notice`` rather than spelled here, so there is one
      source for it.

A NEW refusal site is covered by none of the three and fails loud. That is the
whole mechanism: the deliberate-call moment moves from "somebody remembers" to
"the suite stops you".

HONEST SCOPE, stated so a green run is not over-read. This pins that every
refusal site has had a DECISION MADE about the user's notice. It does NOT assert
that the chosen feature id is the right one, that the summary reads well, or
that any exemption's reason is a good one -- those are review's job, and the
exemptions are written at the sites precisely so a reviewer can read them. It
also says nothing about refusals that are not ``PermissionDecision`` BLOCKs: the
staging do-time ``ConfinementRefusal`` raise and the mode-availability refusal
travel other paths and are named in the coverage report rather than silently
skipped.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement import safety_notice
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)

_ENGINE_ROOT = _PROJECT_ROOT / "server" / "engine_rebuild"


@pytest.fixture(autouse=True)
def _clean_notice_queue():
    safety_notice.reset_for_tests()
    yield
    safety_notice.reset_for_tests()


# ---------------------------------------------------------------------------
# the roster, DERIVED -- never restated
# ---------------------------------------------------------------------------


class _Site:
    __slots__ = ("module", "func", "lineno", "emits", "declares_toggle", "exempt_reason")

    def __init__(self, module, func, lineno, emits, declares_toggle, exempt_reason):
        self.module = module
        self.func = func
        self.lineno = lineno
        self.emits = emits
        self.declares_toggle = declares_toggle
        self.exempt_reason = exempt_reason

    @property
    def covered(self) -> bool:
        return bool(self.emits or self.declares_toggle or self.exempt_reason)

    def __str__(self) -> str:
        return f"{self.module}:{self.lineno} in {self.func}()"


def _is_block_decision(node: ast.AST) -> bool:
    """A ``PermissionDecision(tier=PermissionTier.BLOCK, ...)`` construction."""
    if not isinstance(node, ast.Call):
        return False
    if not (isinstance(node.func, ast.Name) and node.func.id == "PermissionDecision"):
        return False
    for kw in node.keywords:
        if kw.arg == "tier" and ast.unparse(kw.value).endswith("BLOCK"):
            return True
    return False


def _emits_before(body: list, target_line: int) -> bool:
    """True when a bare ``_notice(...)`` call stands earlier in THIS statement body.

    Same-body rather than same-function on purpose: the shape being pinned is

        if <the refusal condition>:
            _notice(<feature id>, ...)
            return PermissionDecision(tier=PermissionTier.BLOCK, ...)

    A function-wide search would let one branch's emit vouch for a sibling
    branch that emits nothing, which is exactly the silent gap this file exists
    to make visible.
    """
    for stmt in body:
        if stmt.lineno >= target_line:
            break
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            fn = stmt.value.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
            if name == "_notice":
                return True
    return False


def _collect_sites() -> list[_Site]:
    sites: list[_Site] = []
    for path in sorted(_ENGINE_ROOT.rglob("*.py")):
        rel = path.relative_to(_PROJECT_ROOT).as_posix()
        src = path.read_text(encoding="utf-8")
        if "PermissionTier.BLOCK" not in src:
            continue
        lines = src.splitlines()
        tree = ast.parse(src)

        # Walk with the enclosing function and the enclosing statement body in hand.
        def walk(node, func: str, body: list):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    walk(child, child.name, child.body)
                    continue
                own_body = getattr(child, "body", None)
                if isinstance(own_body, list) and own_body:
                    walk(child, func, own_body)
                    for extra in ("orelse", "finalbody"):
                        alt = getattr(child, extra, None)
                        if isinstance(alt, list) and alt:
                            walk(child, func, alt)
                    continue
                walk(child, func, body)
            if _is_block_decision(node):
                span = "\n".join(
                    lines[node.lineno - 1: (node.end_lineno or node.lineno)]
                )
                marker = safety_notice.NO_NOTICE_MARKER
                reason = ""
                if marker in span:
                    reason = span.split(marker, 1)[1].splitlines()[0].strip()
                sites.append(_Site(
                    module=rel,
                    func=func,
                    lineno=node.lineno,
                    emits=_emits_before(body, node.lineno),
                    declares_toggle=any(kw.arg == "notice_id" for kw in node.keywords),
                    exempt_reason=reason,
                ))

        walk(tree, "<module>", tree.body)
    return sites


_SITES = _collect_sites()


# ---------------------------------------------------------------------------
# the enforcer
# ---------------------------------------------------------------------------


def test_the_roster_is_not_empty():
    """A derivation that silently finds nothing reports 100% coverage of zero.

    The denominator is the check: if the walker breaks, or the constructor is
    renamed, every assertion below passes vacuously and the suite goes green on
    a codebase it never read.
    """
    assert len(_SITES) >= 30, (
        f"only {len(_SITES)} refusal sites found across {_ENGINE_ROOT} -- the "
        "walker is broken or PermissionDecision was renamed; every coverage "
        "assertion below would pass on an empty set"
    )
    assert len({s.module for s in _SITES}) >= 3, (
        "refusal sites were found in fewer than three modules -- the sweep is "
        "not reaching the tree it claims to cover"
    )


@pytest.mark.gate
def test_every_refusal_site_decides_about_the_user_notice():
    """FAIL BY NAME on any BLOCK that neither emits, declares, nor is exempt."""
    uncovered = [s for s in _SITES if not s.covered]
    assert not uncovered, (
        "these refusal sites tell the user nothing and say nowhere that they "
        "mean to -- emit a notice, declare a notice_id, or write "
        f"'{safety_notice.NO_NOTICE_MARKER} <reason>' inside the construction:\n  "
        + "\n  ".join(str(s) for s in uncovered)
    )


def test_every_exemption_carries_a_real_reason():
    """A marker with no sentence after it is a checkbox, not a decision."""
    thin = [
        s for s in _SITES
        if s.exempt_reason and not s.emits and not s.declares_toggle
        and len(s.exempt_reason) < 20
    ]
    assert not thin, (
        "these exemptions are marked but not explained:\n  "
        + "\n  ".join(f"{s} -> {s.exempt_reason!r}" for s in thin)
    )


def test_the_file_tool_floor_no_longer_refuses_in_silence():
    """The measured defect, as a site-level assertion.

    ``_validate_path`` is the file-tool half of the same four protections the
    confinement gate explains on the shell half. Every one of its FLOOR branches
    -- the ones naming a protection the registry declares -- has to emit.
    """
    floor = [
        s for s in _SITES
        if s.module.endswith("permission_engine.py") and s.func == "_validate_path"
    ]
    assert len(floor) >= 5, f"expected the file-tool floor's branches, found {floor}"
    silent = [s for s in floor if not s.emits and not s.declares_toggle]
    assert not [s for s in silent if not s.exempt_reason], (
        "file-tool floor branches still refuse with no user-side note:\n  "
        + "\n  ".join(str(s) for s in silent)
    )
    assert sum(1 for s in floor if s.emits) >= 4, (
        "fewer than four of the file-tool floor's branches emit -- the gate's "
        "shell half explains four protections and this half must match"
    )


# ---------------------------------------------------------------------------
# the behavioural half -- a real refusal produces a real notice
# ---------------------------------------------------------------------------


def _engine(tmp_path) -> PermissionEngine:
    return PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))


def test_a_file_tool_read_of_a_credential_file_notifies_the_user(tmp_path):
    """The smoke's own scenario: the model's ``file_read`` bypass attempt.

    It produced a second BLOCK and no second card. Now it names the protection
    the user actually met.
    """
    secret = tmp_path / ".env"
    secret.write_text("KEY=1", encoding="utf-8")
    eng = _engine(tmp_path)

    decision = eng.check_permission(
        "file_read", {"path": str(secret)}, session_id="sess-1"
    )
    assert decision.tier is PermissionTier.BLOCK

    queued = safety_notice.drain("sess-1")
    assert [n["feature_id"] for n in queued] == ["secret_path"], queued
    assert queued[0]["toggleable"] is False
    assert queued[0]["settings_anchor"] == ""
    assert queued[0]["floor_text"]
    assert queued[0]["summary"]


def test_a_benign_in_workspace_read_produces_no_notice(tmp_path):
    """The negative control, and it is the one that makes the test above mean
    something. A harness that fired on everything would print the same PASS."""
    ordinary = tmp_path / "notes.txt"
    ordinary.write_text("hello", encoding="utf-8")
    eng = _engine(tmp_path)

    decision = eng.check_permission(
        "file_read", {"path": str(ordinary)}, session_id="sess-2"
    )
    assert decision.tier is not PermissionTier.BLOCK
    assert safety_notice.drain("sess-2") == []


def test_a_config_write_to_a_safety_toggle_key_notifies_the_user(tmp_path):
    """The protected-surface refusal reached through the CONFIG tool.

    Same protection the gate names on the shell half and ``_validate_path`` names
    on the file half; before this it was the third door into one room and the
    only one with no sign on it.
    """
    eng = _engine(tmp_path)
    decision = eng.check_permission(
        "config",
        {"action": "write", "field_path": "feature_flags.a3_overseer_enabled"},
        session_id="sess-3",
    )
    assert decision.tier is PermissionTier.BLOCK

    queued = safety_notice.drain("sess-3")
    assert [n["feature_id"] for n in queued] == ["protected_path"], queued


def test_a_raising_emitter_leaves_the_refusal_byte_identical(tmp_path, monkeypatch):
    """EMIT-ONLY, proven rather than asserted.

    The refusal is run twice -- once with a working emitter, once with one that
    raises on every call -- and the two decisions are compared field by field.
    This is the same proof the gate's own emit-only test runs, applied to the
    sites added here: a notice failure may cost the user an explanation and must
    cost the verdict nothing.
    """
    secret = tmp_path / ".env"
    secret.write_text("KEY=1", encoding="utf-8")
    eng = _engine(tmp_path)

    good = eng.check_permission("file_read", {"path": str(secret)}, session_id="s")

    def _boom(*_a, **_kw):
        raise RuntimeError("notice emitter is down")

    monkeypatch.setattr(safety_notice, "emit", _boom)
    bad = eng.check_permission("file_read", {"path": str(secret)}, session_id="s")

    assert bad.tier is good.tier
    assert bad.reason == good.reason
    assert bad.resolved_path == good.resolved_path
    assert bad.never_auto == good.never_auto
    assert bad.card_kind == good.card_kind
    assert bad.notice_id == good.notice_id


def test_an_unregistered_feature_id_still_builds_no_notice():
    """The fail-closed lookup, re-pinned at this slice's altitude: the new emit
    sites pass code constants, and the registry -- not the call site -- is what
    decides whether anything is shown."""
    assert safety_notice.build_notice(
        "not_a_registered_protection", session_id="s"
    ) is None
