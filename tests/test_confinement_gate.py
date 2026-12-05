"""T1-c confinement gate (Task 3): gate.enforce composes the floor in the frozen
order (axis-1 passthrough -> secrets -> reach -> egress) between classify and
apply_yolo, and CLOSES shell-extracted secret reads that _validate_path never
reaches (the deliberate flip of the T0 boundary tripwire).

Residual boundary (rider 1): the flip covers bash/PS KNOWN-verb reads + bash AST
redirects + PS bare `>`/`>>`/`<` forms. Stream-numbered PS targets, quoted/
embedded operators, unknown verbs, repl code, heredoc bodies, and parse-failures
remain egress-contained residuals -- carded or contained, NOT claimed as closed.
"""
import pytest
from pathlib import Path

from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    PermissionDecision,
    SessionPermConfig,
)
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement.gate import enforce, ConfinementRefusal
from server.engine_rebuild.confinement.effects import (
    Effect,
    EffectSet,
    resolve_effects,
)


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture()
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / ".env").write_text("K=1", encoding="utf-8")
    (root / "main.py").write_text("x", encoding="utf-8")
    return root


def _eng(root, text=""):
    return PermissionEngine(
        SessionPermConfig(working_dir=str(root), user_turn_text=text)
    )


def _enforce(root, pre, eset, **kw):
    return enforce(
        pre, eset,
        session_id=kw.get("session_id", "s"),
        workspace_root=str(Path(root).resolve()),
        pointed=kw.get("pointed", frozenset()),
        egress_policy=kw.get("egress_policy"),
        fetch_url=kw.get("fetch_url"),
        pointed_hosts=kw.get("pointed_hosts", frozenset()),
    )


def _es(tool, *effects, incomplete=False):
    return EffectSet(tool, tuple(effects), (), (), incomplete, ())


_SAFE = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")


# --- composition truth table (spec sec.4 / family doc sec.4 order) ----------

def test_axis1_block_passes_through(ws):
    pre = PermissionDecision(tier=PermissionTier.BLOCK, reason="danger")
    out = _enforce(ws, pre, _es("bash", Effect(str(ws / ".env"), "READ", "shell_extraction")))
    assert out is pre  # a hard BLOCK is never softened by the gate


def test_axis1_never_auto_passes_through(ws):
    pre = PermissionDecision(tier=PermissionTier.ASK_USER, reason="floor", never_auto=True)
    out = _enforce(ws, pre, _es("file_write", Effect(str(ws / "main.py"), "WRITE", "param")))
    assert out is pre


def test_secret_effect_forces_block(ws):
    eset = _es("bash", Effect(str(ws / ".env"), "READ", "shell_extraction"))
    out = _enforce(ws, _SAFE, eset)
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_resolution_incomplete_cards_never_auto(ws):
    out = _enforce(ws, _SAFE, _es("bash", incomplete=True))
    assert out.tier is PermissionTier.ASK_USER and out.never_auto, out.reason


def test_out_of_root_ungranted_write_is_plain_reach_card(ws, tmp_path):
    # T1-e1s / ADR-058 FLIP: the gate's reach card is now a PLAIN ASK_USER
    # (never_auto removed) so bypass's promotion path auto-proceeds it; card_kind
    # "reach" + the offending path still ride so the scope buttons render. (Flipped
    # from test_out_of_root_ungranted_write_cards_never_auto.)
    outside = Effect(str(tmp_path / "away" / "x.py"), "WRITE", "param")
    out = _enforce(ws, _SAFE, _es("file_write", outside))
    assert out.tier is PermissionTier.ASK_USER and not out.never_auto, out.reason
    assert out.card_kind == "reach" and out.resolved_path == str(tmp_path / "away" / "x.py")


def test_clean_in_root_write_unchanged(ws):
    pre = PermissionDecision(tier=PermissionTier.ASK_USER, reason="in-root write")
    out = _enforce(ws, pre, _es("file_write", Effect(str(ws / "main.py"), "WRITE", "param")))
    assert out is pre


def test_granted_out_of_root_write_unchanged(ws, tmp_path):
    away = tmp_path / "away"
    grant_singleton.get_grant_store().grant(str(away.resolve()), "s", "session")
    pre = PermissionDecision(tier=PermissionTier.ASK_USER, reason="granted write")
    out = _enforce(ws, pre, _es("file_write", Effect(str(away / "x.py"), "WRITE", "param")), session_id="s")
    assert out is pre


# --- egress step (structural; T1-e wires the live host-grant card) ----------

class _StubEgress:
    # e1s-R3 [B]: the gate now PEEKS (verdict(url, session_id, consume=False)) and MINTS a
    # once-grant on a pointed host (grant_host). The stub tracks both so the B5 tests can
    # assert the peek is non-consuming and the pointing-as-once-grant fires. The extra
    # verdict params default to the real EgressPolicy.verdict defaults (back-compat).
    def __init__(self, verdict):
        self._v = verdict
        self.grants: list = []          # (host, session_id, scope) minted on pointing
        self.verdict_calls: list = []   # (url, session_id, consume) per peek/consume call

    def verdict(self, url, session_id=None, consume=True, **kw):
        self.verdict_calls.append((url, session_id, consume))
        return self._v

    def grant_host(self, host, *, session_id=None, scope="project"):
        self.grants.append((host, session_id, scope))


def test_egress_novel_host_is_plain_egress_card(ws):
    # T1-e1s / ADR-058 FLIP: the novel-host egress card is now a PLAIN ASK_USER
    # (never_auto removed) so bypass auto-proceeds it; card_kind "egress" + the host
    # still ride. (Flipped from test_egress_novel_host_cards_never_auto.)
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=_StubEgress("novel"), fetch_url="http://evil.example/x")
    assert out.tier is PermissionTier.ASK_USER and not out.never_auto, out.reason
    assert out.card_kind == "egress" and out.resolved_path == "evil.example"


def test_egress_allowed_host_unchanged(ws):
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=_StubEgress("allowed"), fetch_url="http://ok.example/x")
    assert out is _SAFE


def test_egress_user_pointed_host_still_cards(ws):
    # webreach D2 (the LA 2026-11-14 13:58, Claude Code parity) -- REVERSES the
    # T1-e1s rider-4 auto-allow (was test_egress_user_pointed_host_auto_allows): a
    # host in the user's own turn text still gets the egress card; the manual modes
    # show it, auto and bypass promote it. Pointing no longer skips the card.
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=_StubEgress("novel"), fetch_url="http://docs.example/x",
                   pointed_hosts=frozenset({"docs.example"}))
    assert out.tier is PermissionTier.ASK_USER and out.card_kind == "egress", out.reason
    assert out.resolved_path == "docs.example"


def test_egress_unpointed_host_still_cards_taint_guard(ws):
    # T1-e1s T3 TAINT GUARD: a host NOT in the user's own turn text (e.g. named only
    # in a peer-LLM Team-Protocol message or a tool result) still CARDS. pointed_hosts
    # is sourced strictly from SessionPermConfig.user_turn_text (the genuine human
    # turn), so laundered text can never auto-grant egress.
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=_StubEgress("novel"), fetch_url="http://evil.example/x",
                   pointed_hosts=frozenset({"docs.example"}))
    assert out.tier is PermissionTier.ASK_USER and out.card_kind == "egress", out.reason


def test_egress_pointing_mints_no_grant_and_peeks(ws):
    # webreach D2 -- REVERSES e1s-R3 [B] B5 (was test_egress_pointing_mints_once_grant_
    # and_peeks): the site-keyed once-grant a pointed host used to mint was the grant
    # two parallel fetches of one site fought over. Pointing mints NOTHING now; the
    # gate peeks like any other host, and a grant, when one is needed, belongs to the
    # call (egress.call_scope).
    stub = _StubEgress("novel")
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=stub, fetch_url="http://docs.example/x",
                   pointed_hosts=frozenset({"docs.example"}), session_id="sess-P")
    assert out.card_kind == "egress"
    assert stub.grants == []                                       # no grant minted
    assert stub.verdict_calls == [("http://docs.example/x", "sess-P", False)]


def test_egress_card_host_is_the_folded_spelling(ws):
    # checklist item 2: the card names (and the accept grants) the one folded host.
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=_StubEgress("novel"),
                   fetch_url="https://user@WWW.Docs.Example.:8443/x")
    assert out.resolved_path == "docs.example", out.resolved_path


def test_egress_peek_is_non_consuming(ws):
    # e1s-R3 [B]: for a NON-pointed host the gate PEEKS -- it must call verdict with the
    # threaded session_id and consume=False, so a once-grant survives the permission-time
    # check to be spent by the authoritative tool-layer enforcement on the real fetch.
    stub = _StubEgress("allowed")
    out = _enforce(ws, _SAFE, _es("web_fetch"),
                   egress_policy=stub, fetch_url="http://api.example/x", session_id="sess-Q")
    assert out is _SAFE                                          # allowed -> decision unchanged
    assert stub.verdict_calls == [("http://api.example/x", "sess-Q", False)]  # non-consuming peek


# --- THE FLIP: shell secret reads are now closed (rider 1 scope) ------------

def test_shell_secret_read_closed_by_t1c_bash_verb(ws):
    eng = _eng(ws)
    pre = eng.check_permission("bash", {"command": "cat .env"})
    eset = resolve_effects("bash", {"command": "cat .env"}, str(ws))
    out = _enforce(ws, pre, eset)
    assert out.tier is PermissionTier.BLOCK, f"pre={pre.tier} out={out.reason}"


def test_shell_secret_write_closed_by_t1c_bash_redirect(ws):
    # FORWARD SLASHES, deliberately (dequote slice, 2026-08-01). `ws / '.env'`
    # renders native Windows backslashes, and in bash a backslash outside quotes
    # escapes the next character -- so `echo x > C:\tmp\ws\.env` does NOT name
    # that file. Measured end-to-end in GNU bash 5.2.37: it creates `./C:tmpws.env`
    # in the CURRENT directory. The old tokenizer preserved the backslashes and so
    # reported a secret target the shell was never going to touch; the tokenizer
    # now agrees with the shell, which is why this spelling had to become one bash
    # actually parses as a path. The ASSERTION -- a bash redirect at a secret
    # target BLOCKS -- is unchanged; only the false input was corrected.
    cmd = "echo x > " + str(ws / ".env").replace("\\", "/")
    eng = _eng(ws)
    pre = eng.check_permission("bash", {"command": cmd})
    eset = resolve_effects("bash", {"command": cmd}, str(ws))
    out = _enforce(ws, pre, eset)
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_shell_secret_read_closed_by_t1c_ps_verb(ws):
    cmd = "Get-Content .env"
    eng = _eng(ws)
    pre = eng.check_permission("powershell", {"command": cmd})
    eset = resolve_effects("powershell", {"command": cmd}, str(ws))
    out = _enforce(ws, pre, eset)
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_shell_secret_write_closed_by_t1c_ps_bare_redirect(ws):
    cmd = f"Write-Output hi > {ws / '.env'}"
    eng = _eng(ws)
    pre = eng.check_permission("powershell", {"command": cmd})
    eset = resolve_effects("powershell", {"command": cmd}, str(ws))
    out = _enforce(ws, pre, eset)
    assert out.tier is PermissionTier.BLOCK, out.reason


# --- RESIDUAL boundary tripwire (rider 1): NOT claimed as closed ------------

def test_residual_unknown_verb_secret_read_not_blocked(ws):
    """An unknown verb reading a secret extracts NO file effect -> the gate does
    not close it (egress-contained residual). Documents the boundary."""
    cmd = f"frobnicate {ws / '.env'}"
    eset = resolve_effects("bash", {"command": cmd}, str(ws))
    out = _enforce(ws, _SAFE, eset)
    assert out.tier is not PermissionTier.BLOCK, (
        "unknown-verb secret read got BLOCK -- if the verb map grew, update this "
        "residual tripwire deliberately"
    )


def test_residual_repl_secret_read_not_blocked(ws):
    """repl code is not statically analyzed for file effects -> not closed here
    (residual; the OS rung / egress lock are the containment)."""
    cmd = f"open(r'{ws / '.env'}').read()"
    eset = resolve_effects("repl", {"code": cmd}, str(ws))
    out = _enforce(ws, _SAFE, eset)
    assert out.tier is not PermissionTier.BLOCK, out.reason


def test_confinement_refusal_carries_path_and_reason():
    exc = ConfinementRefusal("/x/.env", "secret")
    assert exc.path == "/x/.env" and exc.reason == "secret"
