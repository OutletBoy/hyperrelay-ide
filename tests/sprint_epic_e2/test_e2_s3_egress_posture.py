"""e2-s3 Task 3 -- the egress POSTURE knob (normal | pointed_only | off).

ORACLE PROVENANCE (ADR-022): design §2.5 ("egress pointed-hosts-only or off") and
§5 R-6, plus census row A5 -- never the current code.

TOOL-CLASS SCOPE (census A5, asserted at the bottom rather than only written down):
the posture governs the EGRESS-POLICY surface -- `web_fetch` and tool-issued
requests. A raw socket opened by executed code (`repl`, `bash`) never consults it
and is not covered; that closes at the T2 network-denial rung. "off" therefore
means "model-tool egress refused", NEVER "no network access".

AND THE OTHER DIRECTION, which matters just as much: the posture governs MODEL-TOOL
egress and never the chat-completion transport. Turning egress off must not stop
the user talking to their own LLM.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement.effects import EffectSet
from server.engine_rebuild.confinement.egress import EgressPolicy
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    EGRESS_NORMAL,
    EGRESS_OFF,
    EGRESS_POINTED_ONLY,
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionTier,
)


PROVIDER_HOST = "api.provider.example"
SEED_URL = f"https://{PROVIDER_HOST}/v1/messages"
GRANTED_HOST = "granted.example"
GRANTED_URL = f"https://{GRANTED_HOST}/doc"
NOVEL_URL = "https://novel.example/page"
POINTED_URL = "https://pointed.example/article"


@pytest.fixture(autouse=True)
def _fresh_mem():
    EgressPolicy._reset_mem_for_tests()
    yield
    EgressPolicy._reset_mem_for_tests()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    (rd / "egress").mkdir(parents=True)
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    return rd


@pytest.fixture
def policy(relay):
    """A policy with a provider seed AND a persisted project grant, so every tier
    the posture is supposed to suspend is actually present to be suspended."""
    gf = relay / "egress" / "host-grants.json"
    gf.write_text(json.dumps({"hosts": [GRANTED_HOST]}), encoding="utf-8")
    return EgressPolicy(provider_hosts=frozenset({PROVIDER_HOST}), grant_file=gf)


def _set_posture(relay: Path, posture: str) -> None:
    (relay / SECURITY_SETTINGS_FILENAME).write_text(
        json.dumps({"egress_posture": posture}), encoding="utf-8",
    )


_SAFE = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")


def _gate(ws, policy, url, pointed_hosts=frozenset(), session="s"):
    return enforce(
        _SAFE, EffectSet("web_fetch", (), (), (), False, ()),
        session_id=session, workspace_root=str(ws), pointed=frozenset(),
        egress_policy=policy, fetch_url=url, pointed_hosts=pointed_hosts,
    )


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _rank(d: PermissionDecision) -> int:
    if d.tier is PermissionTier.BLOCK:
        return 3
    if d.never_auto:
        return 2
    if d.tier is PermissionTier.ASK_USER:
        return 1
    return 0


# ----------------------------------------------------------------------
# T3.1 -- normal is today (the regression pin)
# ----------------------------------------------------------------------

def test_normal_is_byte_identical_to_today(relay, policy):
    _set_posture(relay, EGRESS_NORMAL)
    assert policy.verdict(SEED_URL) == "allowed"
    assert policy.verdict(GRANTED_URL) == "allowed"
    assert policy.verdict(NOVEL_URL) == "novel"
    assert policy.verdict("not a url at all") == "novel"


def test_no_posture_file_at_all_is_today(relay, policy):
    """Every existing install is in this state."""
    assert not (relay / SECURITY_SETTINGS_FILENAME).exists()
    assert policy.verdict(SEED_URL) == "allowed"
    assert policy.verdict(NOVEL_URL) == "novel"


def test_normal_still_cards_a_novel_host_at_the_gate(relay, policy, ws):
    _set_posture(relay, EGRESS_NORMAL)
    out = _gate(ws, policy, NOVEL_URL)
    assert out.tier is PermissionTier.ASK_USER
    assert out.card_kind == "egress"
    assert out.never_auto is False


# ----------------------------------------------------------------------
# T3.2 -- off refuses every model-tool destination
# ----------------------------------------------------------------------

@pytest.mark.parametrize("url", [SEED_URL, GRANTED_URL, NOVEL_URL,
                                 "https://localhost/x", "http://127.0.0.1/x"])
def test_off_refuses_every_destination_including_the_seed(relay, policy, url):
    """MUTANT: "off" is implemented as "grants suspended", leaving the provider seed
    and loopback still allowed -- so a model tool can still reach the provider host
    and the app's own control plane while the user believes egress is off."""
    _set_posture(relay, EGRESS_OFF)
    assert policy.verdict(url) == "refused"


def test_off_refuses_a_session_grant_and_a_once_grant(relay, policy):
    _set_posture(relay, EGRESS_NORMAL)
    policy.grant_host("sess.example", session_id="s", scope="session")
    policy.grant_host("once.example", session_id="s", scope="once")
    assert policy.verdict("https://sess.example/x", "s") == "allowed"
    _set_posture(relay, EGRESS_OFF)
    assert policy.verdict("https://sess.example/x", "s") == "refused"
    assert policy.verdict("https://once.example/x", "s") == "refused"


def test_off_does_not_consume_the_once_grant_it_refuses(relay, policy):
    """A refusal must not spend the grant -- otherwise switching back to normal
    silently costs the user a grant they never used."""
    _set_posture(relay, EGRESS_NORMAL)
    policy.grant_host("once.example", session_id="s", scope="once")
    _set_posture(relay, EGRESS_OFF)
    assert policy.verdict("https://once.example/x", "s") == "refused"
    _set_posture(relay, EGRESS_NORMAL)
    assert policy.verdict("https://once.example/x", "s") == "allowed"


def test_off_blocks_at_the_gate_and_ignores_pointing(relay, policy, ws):
    """MUTANT: the gate's pointed auto-allow runs ahead of the posture, so naming a
    URL in your own message reopens egress the user switched off."""
    _set_posture(relay, EGRESS_OFF)
    out = _gate(ws, policy, POINTED_URL, pointed_hosts=frozenset({"pointed.example"}))
    assert out.tier is PermissionTier.BLOCK, out.reason
    assert out.card_kind == ""
    assert out.notice_id == "egress_posture"


def test_off_mints_no_once_grant_for_a_pointed_host(relay, policy, ws):
    """The pointed branch mints a once-grant as its mechanism. If the posture check
    ran after it, `off` would leave a live grant behind for the next fetch."""
    _set_posture(relay, EGRESS_OFF)
    _gate(ws, policy, POINTED_URL, pointed_hosts=frozenset({"pointed.example"}))
    assert policy.live_hosts("s") == [{"host": GRANTED_HOST, "scope": "project"}]


# ----------------------------------------------------------------------
# T3.3 -- pointed_only: pointing is the ONLY tier that survives
# ----------------------------------------------------------------------

def test_pointed_only_suspends_the_seed_and_the_project_grant(relay, policy):
    _set_posture(relay, EGRESS_POINTED_ONLY)
    assert policy.verdict(SEED_URL) == "refused"
    assert policy.verdict(GRANTED_URL) == "refused"
    assert policy.verdict(NOVEL_URL) == "refused"


def test_pointed_only_suspends_a_session_grant(relay, policy):
    _set_posture(relay, EGRESS_NORMAL)
    policy.grant_host("sess.example", session_id="s", scope="session")
    _set_posture(relay, EGRESS_POINTED_ONLY)
    assert policy.verdict("https://sess.example/x", "s") == "refused"


def test_pointed_only_passes_a_user_pointed_url_end_to_end(relay, policy, ws):
    """A pointed site is the ONE kind that survives this posture -- and it must
    survive ALL THE WAY to the tool layer, which re-checks.

    webreach D2 (the LA 2026-11-14 13:58) CHANGED the mechanism: pointing no longer
    skips the card or mints a site-keyed once-grant (two parallel fetches fought over
    it). A pointed site is ASKABLE here -- the manual modes card it, auto and bypass
    promote it -- and the grant that lets the fetch through belongs to the CALL
    (egress.call_scope). Before: `assert out is _SAFE` and a minted once-grant.

    MUTANT: pointed_only is implemented as "refuse everything except the gate's
    early return", which passes at permission time and then refuses at the real
    fetch -- the user points at a URL, approves, and it still fails."""
    from server.engine_rebuild.confinement import egress as egress_mod

    _set_posture(relay, EGRESS_POINTED_ONLY)
    out = _gate(ws, policy, POINTED_URL, pointed_hosts=frozenset({"pointed.example"}))
    assert out.tier is PermissionTier.ASK_USER and out.card_kind == "egress", out.reason
    assert policy.live_hosts("s") == [{"host": GRANTED_HOST, "scope": "project"}]
    # ...and the authoritative tool-layer check honours the call's grant, reading
    # the pointed site from the call's scope.
    with egress_mod.call_scope("s", "tu-1", frozenset({"pointed.example"})):
        assert policy.verdict(POINTED_URL, "s") == "novel"
        EgressPolicy.grant_call("s", "tu-1", host="pointed.example")
        assert policy.verdict(POINTED_URL, "s") == "allowed"
        assert policy.verdict(NOVEL_URL, "s") == "refused"     # unpointed: still refused
    assert policy.verdict(POINTED_URL, "s") == "refused"       # the call ended


def test_pointed_only_blocks_a_model_initiated_novel_host_at_the_gate(relay, policy, ws):
    _set_posture(relay, EGRESS_POINTED_ONLY)
    out = _gate(ws, policy, NOVEL_URL)
    assert out.tier is PermissionTier.BLOCK, out.reason
    assert out.notice_id == "egress_posture"


def test_pointed_only_blocks_a_previously_granted_host_at_the_gate(relay, policy, ws):
    """PLAN Task 3, explicitly: previously-granted hosts refuse."""
    _set_posture(relay, EGRESS_POINTED_ONLY)
    out = _gate(ws, policy, GRANTED_URL)
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_a_suspended_grant_is_not_deleted(relay, policy):
    """Suspension, not revocation: the user's grants come back when the posture
    does. MUTANT: the posture prunes the grant file and the user silently loses
    every host they ever approved."""
    _set_posture(relay, EGRESS_OFF)
    policy.verdict(GRANTED_URL)
    _set_posture(relay, EGRESS_NORMAL)
    assert policy.verdict(GRANTED_URL) == "allowed"
    assert {g["host"] for g in policy.live_hosts()} == {GRANTED_HOST}


# ----------------------------------------------------------------------
# T3.4 -- the authoritative tool-layer enforcement honours the posture
# ----------------------------------------------------------------------

def test_the_tool_layer_refuses_a_posture_refusal(relay, monkeypatch):
    """THE test that decides whether this knob is real. `web_fetch._egress_refusal`
    is the authoritative single-shot enforcement and it tested `== "novel"`. A new
    verdict token that is not "novel" sails straight through it -- the knob would
    card at permission time and then FETCH ANYWAY.

    MUTANT: exactly that -- add the token, forget the consumer."""
    from server.engine_rebuild.tools import web_fetch

    gf = relay / "egress" / "host-grants.json"
    gf.write_text(json.dumps({"hosts": [GRANTED_HOST]}), encoding="utf-8")
    monkeypatch.setattr(
        web_fetch, "_get_egress_policy",
        lambda: EgressPolicy(provider_hosts=frozenset({PROVIDER_HOST}), grant_file=gf),
    )

    _set_posture(relay, EGRESS_NORMAL)
    assert web_fetch._egress_refusal(GRANTED_URL, "s") is None

    _set_posture(relay, EGRESS_OFF)
    refusal = web_fetch._egress_refusal(GRANTED_URL, "s")
    assert refusal is not None and refusal.is_error


def test_the_tool_layer_refusal_does_not_name_a_switch_to_flip(relay, monkeypatch):
    """Design §2.3 user-only wiring: the MODEL gets a terse rule-blind refusal. A
    model-readable "turn X off to continue" is a social-engineering script, and this
    string lands in the tool result, which is conversation history next turn."""
    from server.engine_rebuild.tools import web_fetch

    gf = relay / "egress" / "host-grants.json"
    gf.write_text('{"hosts": []}', encoding="utf-8")
    monkeypatch.setattr(
        web_fetch, "_get_egress_policy",
        lambda: EgressPolicy(provider_hosts=frozenset(), grant_file=gf),
    )
    _set_posture(relay, EGRESS_OFF)
    text = web_fetch._egress_refusal(NOVEL_URL, "s").content.lower()
    for lure in ("setting", "settings", "toggle", "switch", "enable", "turn it on",
                 "egress_posture", "security tab"):
        assert lure not in text, f"the refusal must not coach the model: {lure!r}"


# ----------------------------------------------------------------------
# T3.5 -- BOTH DIRECTIONS: the chat transport is not governed by this knob
# ----------------------------------------------------------------------

@pytest.mark.gate
def test_no_provider_stream_module_consults_the_egress_policy():
    """The structural half of "the posture governs MODEL-TOOL egress, never the chat
    completion transport". Derived at test time from the module glob rather than a
    hand-list, so a provider added next month is covered by absence (ADR-072).

    MUTANT: someone wires the posture into the bridge "for consistency" and turning
    egress off stops the user talking to their own LLM."""
    stream_dir = _PROJECT_ROOT / "server" / "engine_rebuild"
    modules = sorted(stream_dir.glob("*_stream.py"))
    assert len(modules) >= 6, f"expected the provider stream roster, found {modules}"
    offenders = []
    for m in modules:
        src = m.read_text(encoding="utf-8")
        if re.search(r"confinement[.\s]*(import\s+)?egress|EgressPolicy|egress_posture",
                     src):
            offenders.append(m.name)
    assert offenders == [], (
        f"the chat transport must not consult the egress posture: {offenders}"
    )


def test_the_posture_governs_the_model_tool_surface_even_for_a_seed_host(relay, policy):
    """The behavioural half of the same claim, in the other direction: the seed
    exists so a MODEL TOOL may fetch a provider host, and "off" refuses that. The
    bridge is unaffected because it never asks -- see the test above."""
    _set_posture(relay, EGRESS_OFF)
    assert policy.verdict(SEED_URL) == "refused"


# ----------------------------------------------------------------------
# T3.6 -- SUBTRACT-ONLY over both axes (rider 1 + rail 6)
# ----------------------------------------------------------------------

_URL_SHAPES = [
    ("seed", SEED_URL),
    ("project-grant", GRANTED_URL),
    ("novel", NOVEL_URL),
    ("loopback", "http://127.0.0.1:8000/api"),
    ("localhost-name", "http://localhost:8000/api"),
    ("unparseable", "not-a-url"),
    ("scheme-only", "https://"),
    ("uppercase-host", "https://GRANTED.EXAMPLE/x"),
    ("port", f"https://{GRANTED_HOST}:8443/x"),
]


@pytest.mark.parametrize("stricter", [EGRESS_POINTED_ONLY, EGRESS_OFF])
def test_each_stricter_posture_is_subtract_only_at_the_verdict(relay, policy, stricter):
    order = {"allowed": 0, "novel": 1, "refused": 2}
    for label, url in _URL_SHAPES:
        _set_posture(relay, EGRESS_NORMAL)
        base = policy.verdict(url, "s", consume=False)
        _set_posture(relay, stricter)
        strict = policy.verdict(url, "s", consume=False)
        assert order[strict] >= order[base], f"{stricter}/{label}"


@pytest.mark.parametrize("stricter", [EGRESS_POINTED_ONLY, EGRESS_OFF])
def test_each_stricter_posture_is_subtract_only_at_the_gate(relay, policy, ws, stricter):
    for label, url in _URL_SHAPES:
        for pointed in (frozenset(), frozenset({GRANTED_HOST, "novel.example"})):
            _set_posture(relay, EGRESS_NORMAL)
            base = _gate(ws, policy, url, pointed_hosts=pointed)
            _set_posture(relay, stricter)
            strict = _gate(ws, policy, url, pointed_hosts=pointed)
            assert _rank(strict) >= _rank(base), f"{stricter}/{label}/pointed={bool(pointed)}"


# ----------------------------------------------------------------------
# T3.7 -- the honest limit, asserted
# ----------------------------------------------------------------------

def test_the_posture_is_never_consulted_without_a_fetch_url(relay, policy, ws):
    """Census A5: a raw socket opened by executed code never reaches this surface.
    The closest assertable proxy is that the gate's egress step is entered ONLY when
    a caller supplies a policy AND a url -- i.e. from the web_fetch dispatch path.
    A `bash curl` (no fetch_url threaded) passes this step untouched, which is
    exactly the residual the guide must state rather than paper over."""
    _set_posture(relay, EGRESS_OFF)
    out = enforce(
        _SAFE, EffectSet("bash", (), (), (), False, ()),
        session_id="s", workspace_root=str(ws), pointed=frozenset(),
        egress_policy=None, fetch_url=None,
    )
    assert out is _SAFE
