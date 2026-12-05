"""reasonday-d1 -- a Claude model's effort levels, default level and thinking
headers come from its capability profile, never from its name.

Plan: docs/PLANS/rebuild-engine/2026-11-17-reasonday-d1-claude-levels-read-the-profile.md
(parent: 2026-11-17-reasonday-every-model-gets-its-reasoning-level-the-day-it-ships.md,
rule A4). Before this slice, six name sets decided a Claude model's reasoning:
effort_system's effort / max / xhigh / default-level sets, api_headers' GA
thinking prefixes and thinking_config's interleaved prefixes. A Claude model
released tomorrow, asked for xhigh, was sent its default level instead and the
loop refused the run. Now every answer is read from the resolved profile
(``effort_tiers``, ``effort_default``, ``interleaved_beta_unneeded``,
``thinking_adaptive``), so the newest row -- or the provider's route facts --
is the whole onboarding.

The oracle: the six old sets are copied below, and every manifest row (all
providers, not only Claude) must answer exactly as they did, except the
corrections listed in ``CORRECTIONS``, each with its reason. A difference not
listed fails; a listed correction that is no longer a difference fails too.
Fake keys only; no network, no model call.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_RELAY = ROOT / "tools" / "cc-relay"
if str(_RELAY) not in sys.path:
    sys.path.insert(0, str(_RELAY))

from lib import effort_wire as effortlib  # noqa: E402

from server.engine_rebuild import anthropic_stream, vertex_stream  # noqa: E402
from server.engine_rebuild.api_headers import (  # noqa: E402
    INTERLEAVED_THINKING_HEADER, HeaderContext, assemble_beta_headers)
from server.engine_rebuild.capabilities import resolve  # noqa: E402
from server.engine_rebuild.effort_system import (  # noqa: E402
    EffortLevel, effort_is_depth_control, get_effort_config, is_max_effort_capable,
    resolve_effort_for_provider, resolve_request_effort, roster_effort_options)
from server.engine_rebuild.model_router import get_model_config  # noqa: E402
from server.engine_rebuild.thinking_config import supports_interleaved_thinking  # noqa: E402
from server.routes.stream_request_parser import parse_stream_request  # noqa: E402

MANIFEST = json.loads((ROOT / "server/engine_rebuild/capabilities/manifest_data.json")
                      .read_text(encoding="utf-8"))["entries"]
ALLOWED = ROOT / "tests" / "anymodel_name_checks_allowed.json"
VERTEX_CLAUDE = "publishers/anthropic/models/"
NEWEST_CLAUDE = "claude-opus-5-5"
ASKS = (None, "", "low", "medium", "high", "xhigh", "max", "minimal", "hgih")
SAVED = (None, "low", "medium", "high", "xhigh", "max", "junk")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """An empty live cache and learned file in a temporary folder, and none of
    the operator's thinking / effort overrides."""
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
                 "HYPERRELAY_MAX_THINKING_TOKENS", "HYPERRELAY_DISABLE_THINKING"):
        monkeypatch.delenv(name, raising=False)


# ===========================================================================
# The oracle: the six name sets as they stood on master a7a7eaaa6, copied
# ===========================================================================

_OLD_EFFORT_PREFIXES = ("claude-opus-4", "claude-sonnet-4")
_OLD_EFFORT_ALIASES = frozenset({"opus", "sonnet", "default"})
_OLD_MAX_PREFIXES = ("claude-opus-4",)
_OLD_MAX_ALIASES = frozenset({"opus"})
_OLD_DEFAULTS = {"claude-opus-5-5": "medium"}
_OLD_XHIGH = frozenset({"claude-opus-5-5", "claude-opus-5"})
_OLD_GA = frozenset({"claude-opus-4-7", "claude-opus-4.7", "claude-opus-4-6",
                     "claude-sonnet-4-6", "claude-opus-4.6", "claude-sonnet-4.6",
                     "claude-haiku-4-5", "claude-haiku-4.5"})
_OLD_GA_ALIASES = frozenset({"opus", "sonnet", "haiku", "default"})
_OLD_INTERLEAVED = ("claude-opus-4", "claude-sonnet-4", "claude-haiku-4")
_OLD_INTERLEAVED_ALIASES = frozenset({"opus", "sonnet", "haiku", "default"})
_LEVELS = {"low": EffortLevel.LOW, "medium": EffortLevel.MEDIUM, "high": EffortLevel.HIGH,
           "xhigh": EffortLevel.XHIGH, "max": EffortLevel.MAX}


def _old_by_prefix(model, prefixes, aliases):
    low = model.lower()
    return low in aliases or any(low.startswith(p) for p in prefixes)


def _old_effort_sent(cfg):
    if not cfg.supports_effort:
        return False
    return (_old_by_prefix(cfg.model_id, _OLD_EFFORT_PREFIXES, _OLD_EFFORT_ALIASES)
            or effort_is_depth_control(cfg))


def _old_max(cfg):
    return _old_by_prefix(cfg.model_id, _OLD_MAX_PREFIXES, _OLD_MAX_ALIASES)


def _old_roster(cfg):
    if not effort_is_depth_control(cfg):
        return {"wired": False, "levels": [], "default": None}
    xhigh = cfg.model_id.lower() in _OLD_XHIGH
    levels = [lv for lv in ("low", "medium", "high", "xhigh", "max") if lv != "xhigh" or xhigh]
    return {"wired": True, "levels": levels,
            "default": _OLD_DEFAULTS.get(cfg.model_id.lower(), "high")}


def _old_request_effort(raw, params, cfg):
    default = _OLD_DEFAULTS.get(cfg.model_id.lower(), "high")
    if raw:
        level = _LEVELS.get(str(raw).lower().strip())
        if level is not EffortLevel.XHIGH or cfg.model_id.lower() in _OLD_XHIGH:
            return level
        if not effort_is_depth_control(cfg):
            return None
        return _LEVELS[default]
    if not effort_is_depth_control(cfg):
        return None
    saved = str((params or {}).get("reasoning_effort") or "").lower().strip()
    if saved in _old_roster(cfg)["levels"]:
        return _LEVELS[saved]
    return _LEVELS[default]


def _old_header(cfg):
    """The interleaved header on a request that sends thinking, on the route
    the model is served on (only an Anthropic request carries beta headers)."""
    if cfg.provider.value != "anthropic":
        return False
    if not cfg.supports_thinking or cfg.thinking_adaptive:
        return False
    return not _old_by_prefix(cfg.model_id, tuple(_OLD_GA), _OLD_GA_ALIASES)


def _old_interleaved(cfg):
    return _old_by_prefix(cfg.model_id, _OLD_INTERLEAVED, _OLD_INTERLEAVED_ALIASES)


def _new_header(cfg):
    ctx = HeaderContext(model=cfg.model_id, provider=cfg.provider.value,
                        has_thinking=cfg.supports_thinking,
                        thinking_adaptive=cfg.thinking_adaptive)
    return INTERLEAVED_THINKING_HEADER in assemble_beta_headers(ctx)


def test_the_header_oracle_reaches_the_rows_that_send_it():
    """The header answer is compared on rows that really get the header: the
    old sets sent it for these non-adaptive Claude rows, and still do."""
    sent = sorted(k for k in MANIFEST if _old_header(get_model_config(k)))
    assert {"claude-opus-4", "claude-opus-4.5", "claude-sonnet-4",
            "claude-sonnet-4.5"} <= set(sent), sent
    assert all(_new_header(get_model_config(k)) for k in sent)
    assert not _new_header(get_model_config("claude-haiku-4-5"))


def _answers(cfg, old):
    """Every answer the six sets used to give, for one model."""
    out = {
        "effort_sent": (_old_effort_sent(cfg) if old
                        else bool(get_effort_config(EffortLevel.HIGH, cfg.model_id, cfg))),
        "max": _old_max(cfg) if old else is_max_effort_capable(cfg.model_id),
        "roster": _old_roster(cfg) if old else roster_effort_options(cfg),
        "header": _old_header(cfg) if old else _new_header(cfg),
        "interleaved": (_old_interleaved(cfg) if old
                        else supports_interleaved_thinking(cfg.model_id)),
    }
    fn = _old_request_effort if old else resolve_request_effort
    for raw in ASKS:
        for saved in SAVED:
            params = None if saved is None else {"reasoning_effort": saved}
            out[f"request:{raw}:{saved}"] = fn(raw, params, cfg)
    return out


# Every answer that changed on purpose: (row, answer) -> why. Nothing else may.
_DEPTH_ROWS_WITH_MAX = ("claude-fable-5", "claude-fable-5-1", "claude-fable-5-2",
                        "claude-haiku-5-5", "claude-opus-5", "claude-opus-5-5",
                        "claude-sonnet-5", "claude-sonnet-5-5", "default", "sonnet")
_MAX_WHY = ("the roster already offers max for this model and the engine sends "
            "output_config.effort=max; the old opus-4-only set hid max from the chat "
            "picker (agent capabilities' is_max_effort_capable). The effort page "
            "(platform.claude.com/docs/en/build-with-claude/effort, read 2026-11-17) "
            "lists max for it; on Anthropic direct only a manual budget changes, which "
            "this adaptive-only model never sends")
_ADAPTIVE_WHY = ("adaptive thinking interleaves automatically (extended-thinking page, "
                 "read 2026-11-17); the old Claude-4-prefix list said no. "
                 "supports_interleaved_thinking has no caller in the engine")
CORRECTIONS = {
    **{(row, "max"): _MAX_WHY for row in _DEPTH_ROWS_WITH_MAX},
    **{(row, "interleaved"): _ADAPTIVE_WHY for row in _DEPTH_ROWS_WITH_MAX
       if row not in ("default", "sonnet")},
    ("claude-haiku-4-5", "interleaved"): (
        "'Claude Haiku 4.5 does not support interleaved thinking' (extended-thinking "
        "page, read 2026-11-17); no caller in the engine"),
    ("haiku", "interleaved"): "the haiku alias row is Haiku 4.5's (see claude-haiku-4-5)",
    # reasonday-d3 fix 1 (2026-11-18): the claude-opus-4 row (Opus 4 / 4.1) no
    # longer says it takes effort -- effort began with Opus 4.5 (the claude-api
    # reference, shared/model-migration.md, read 2026-11-18) -- so the old
    # opus-4 prefix's max is gone with it.
    ("claude-opus-4", "max"): (
        "Opus 4 takes no effort parameter, so no effort level, max included, is "
        "offered or sent (claude-api reference, shared/model-migration.md)"),
    ("claude-", "interleaved"): (
        "the catch-all Claude row does not say the interleaved beta is useless to it "
        "(the header answer is unchanged), and a model that takes that beta "
        "interleaves; no caller"),
}


def _differences():
    diffs = {}
    for key in sorted(MANIFEST):
        cfg = get_model_config(key)
        old, new = _answers(cfg, old=True), _answers(cfg, old=False)
        for name in old:
            if old[name] != new[name]:
                diffs.setdefault((key, name.split(":")[0]), []).append(
                    (name, old[name], new[name]))
    return diffs


def test_every_claude_row_answers_as_before():
    """Every manifest row -- Claude and every other provider -- gives the old
    sets' answer for effort sent, max, roster levels and default, the parsed
    request level (every ask x every saved knob), the interleaved header and
    interleaved support; the only differences are the listed corrections."""
    diffs = _differences()
    corrections = {**CORRECTIONS, **_d4_corrections()}
    unlisted = {k: v for k, v in diffs.items() if k not in corrections}
    assert not unlisted, unlisted
    stale = sorted(k for k in corrections if k not in diffs)
    assert not stale, stale


# reasonday-d4 (2026-11-18): a NON-Claude row whose roster now offers levels
# answers differently on purpose -- its roster offers its own levels and its
# request runs at the saved word or that default. No Claude row is corrected
# here, so every Claude row still answers exactly as before.
_D4_WHY = ("reasonday-d4: the roster offers this non-Claude model's own levels and "
           "its request runs at the saved word or the default the roster marks")


def _d4_corrections():
    out = {}
    for key in MANIFEST:
        cfg = get_model_config(key)
        family = resolve(key, {"provider": cfg.provider.value, "model": key}).capability_family
        if family != "anthropic" and roster_effort_options(cfg)["wired"]:
            out[(key, "roster")] = out[(key, "request")] = _D4_WHY
    return out


# ===========================================================================
# The wire oracle (fix round 1, F1): what each bridge SENDS, old against new
# ===========================================================================
# The old code, copied: master's effort_system decided by these id tests. On
# a Vertex spelling (publishers/anthropic/models/<id>) the id never started
# with a Claude prefix, so MAX always ran as HIGH there and no word was kept.

def _old_offered(cfg):
    xhigh = cfg.model_id.lower() in _OLD_XHIGH
    return [lv for lv in ("low", "medium", "high", "xhigh", "max") if lv != "xhigh" or xhigh]


def _old_pr():
    """profile_reasoning as master's effort_system answered it, by id."""
    import types

    from server.engine_rebuild import profile_reasoning as real
    shim = types.SimpleNamespace(**{k: getattr(real, k) for k in dir(real)
                                    if not k.startswith("__")})
    shim.takes_effort_field = lambda cfg: _old_by_prefix(
        cfg.model_id, _OLD_EFFORT_PREFIXES, _OLD_EFFORT_ALIASES)
    shim.takes_max = _old_max
    shim.max_runs_as_max = _old_max
    shim.keeps_xhigh = lambda cfg: cfg.model_id.lower() in _OLD_XHIGH
    shim.offered_effort_levels = _old_offered
    shim.effort_default = lambda cfg: _OLD_DEFAULTS.get(cfg.model_id.lower(), "high")
    shim.nearest_offered_below = lambda cfg, word: None  # old: the default instead
    return shim


_CLAUDE_ROWS = sorted(k for k in MANIFEST if get_model_config(k).provider.value == "anthropic")
_WIRE_LEVELS = ("low", "medium", "high", "xhigh", "max")


def _wires(bare_on_vertex=False):
    """Every Claude row's request at every level: Anthropic direct for the
    bare id, Vertex for its Vertex spelling (and, for the cap invariant, the
    bare id on the Vertex bridge too)."""
    out = {}
    for key in _CLAUDE_ROWS:
        for ask in _WIRE_LEVELS:
            out[(key, "anthropic", ask)] = anthropic_stream._build_request_params(
                _ctx("anthropic", key, ask))
            for mid in ((key, VERTEX_CLAUDE + key) if bare_on_vertex else (VERTEX_CLAUDE + key,)):
                out[(mid, "vertex", ask)] = _vertex_body(mid, ask)
    return out


# The only requests that change (fix round 2, SUPERVISOR's ruling on item 1):
# a Claude budget row on Vertex whose output cap (8192) is below the HIGH
# budget (16000) was sent a budget the provider refuses; the clamp shared with
# the Anthropic direct path now sends 8191 (one below maxOutputTokens).
_CLAMP_WHY = ("thinkingBudget 16000 at or above maxOutputTokens 8192 is refused; "
              "budget_below_cap sends 8191, as the Anthropic direct path's clamp does")
WIRE_CORRECTIONS = {
    (VERTEX_CLAUDE + row, "vertex", ask): _CLAMP_WHY
    for row in ("claude-haiku-4", "claude-haiku-4-5", "haiku") for ask in ("high", "max")
}


def test_no_claude_row_changes_what_it_sends_on_any_spelling(monkeypatch):
    """F1: the request body each bridge builds for every Claude manifest row,
    bare and Vertex-spelled, at low..max, equals what master built -- master's
    id tests copied as the old effort_system logic, and no budget clamp on the
    old Vertex side -- except exactly the requests in WIRE_CORRECTIONS (a
    Vertex budget row asked for max still sends HIGH's budget)."""
    from server.engine_rebuild import effort_system
    new = _wires()
    monkeypatch.setattr(effort_system, "_pr", _old_pr())
    monkeypatch.setattr(vertex_stream, "budget_below_cap", lambda cfg, _cap, _mc: cfg)
    old = _wires()
    changed = sorted(k for k in old if json.dumps(old[k], sort_keys=True, default=str)
                     != json.dumps(new[k], sort_keys=True, default=str))
    assert len(old) == len(_CLAUDE_ROWS) * len(_WIRE_LEVELS) * 2 and len(_CLAUDE_ROWS) >= 20
    assert set(changed) == set(WIRE_CORRECTIONS), [
        (k, old[k].get("generationConfig", old[k].get("thinking")),
         new[k].get("generationConfig", new[k].get("thinking")))
        for k in sorted(set(changed) ^ set(WIRE_CORRECTIONS))[:6]]
    for k in WIRE_CORRECTIONS:
        assert _budget_and_cap(old[k]) == (16_000, 8_192), k
        assert _budget_and_cap(new[k]) == (8_191, 8_192), k
        assert ({**old[k]["generationConfig"], "thinkingConfig": None}
                == {**new[k]["generationConfig"], "thinkingConfig": None}), k


def _gemini_rows():
    return sorted(k for k in MANIFEST
                  if resolve(k, {"provider": "google", "model": k}).capability_family == "google")


def test_every_gemini_row_on_vertex_sends_what_master_sent(monkeypatch):
    """Item 1(i): the clamp is scoped to rows whose profile says Anthropic, so
    every Gemini row's Vertex body, at every level, equals master's (no clamp);
    the Gemini 2.5 budget-versus-cap question is IMPROVEMENTS row 424."""
    gemini = _gemini_rows()
    assert len(gemini) >= 8 and "gemini-2.5-flash" in gemini

    def bodies():
        return {(k, ask): _vertex_body("publishers/google/models/" + k, ask)
                for k in gemini for ask in (None,) + _WIRE_LEVELS}
    new = bodies()
    monkeypatch.setattr(vertex_stream, "budget_below_cap", lambda cfg, _cap, _mc: cfg)
    old = bodies()
    assert [k for k in old if old[k] != new[k]] == []
    reaching = [k for k, b in new.items() if (_budget_and_cap(b)[0] or 0) >= 8_192
                and _budget_and_cap(b)[1] == 8_192]
    assert reaching, "the test reaches a Gemini row whose budget meets its cap"


def test_the_wire_oracle_sees_a_vertex_budget_row_at_max():
    """The oracle reaches the case F1 found: a Vertex-spelled budget row asked
    for max carries a thinkingBudget (so a change there would show)."""
    body = _vertex_body(VERTEX_CLAUDE + "claude-opus-4", "max")
    assert body["generationConfig"]["thinkingConfig"]["thinkingBudget"] == 16_000


def _invented_budget_body(cap, ask, *, mode=None, budget=None):
    """A Vertex Claude budget row whose output cap is *cap*: claude-opus-4's
    record with a smaller limit (its MAX/HIGH tiers then overflow it)."""
    import dataclasses

    from server.engine_rebuild.thinking_config import ThinkingSpec
    ctx = _ctx("vertex", VERTEX_CLAUDE + "claude-opus-4", ask)
    mc = dataclasses.replace(ctx.model_config, max_output_tokens=cap, max_output_known=True)
    changes = {"model_config": mc}
    if mode is not None:
        changes["thinking_spec"] = ThinkingSpec(mode=mode, budget_tokens=budget)
    return json.loads(vertex_stream.serialize_request_body(dataclasses.replace(ctx, **changes)))


def _budget_and_cap(body):
    gen = body["generationConfig"]
    return (gen.get("thinkingConfig") or {}).get("thinkingBudget"), gen.get("maxOutputTokens")


@pytest.mark.parametrize("ask", [None, "low", "medium", "high", "xhigh", "max"])
@pytest.mark.parametrize("cap", [2_000, 8_000, 16_000, 16_001, 40_000])
def test_a_vertex_budget_never_reaches_the_output_cap(cap, ask):
    """F1(b): for any row, a Vertex request's thinkingBudget stays below its
    maxOutputTokens -- brought under it by the same clamp the Anthropic direct
    path uses (minimum 1024, below max_tokens)."""
    budget, sent_cap = _budget_and_cap(_invented_budget_body(cap, ask))
    assert sent_cap == cap
    assert budget is None or 1_024 <= budget < cap, (budget, cap)


def test_an_explicit_budget_over_the_cap_is_clamped_and_one_under_it_is_kept():
    from server.engine_rebuild.thinking_config import ThinkingMode
    over = _invented_budget_body(8_000, None, mode=ThinkingMode.ENABLED, budget=50_000)
    assert _budget_and_cap(over) == (7_999, 8_000)
    under = _invented_budget_body(8_000, None, mode=ThinkingMode.ENABLED, budget=600)
    assert _budget_and_cap(under) == (600, 8_000)  # only a budget AT the cap is touched


def test_a_cap_too_small_for_any_valid_budget_sends_no_thinking_budget():
    """No budget is both >= 1024 and < 1000: the request goes without one
    (announced in the log), never with a budget the provider rejects."""
    body = _invented_budget_body(1_000, "max")
    budget, cap = _budget_and_cap(body)
    assert budget is None and cap == 1_000


def test_the_config_in_hand_is_what_answers_the_default_and_the_interleaved_beta():
    """F3: a caller's own config or profile -- here the newest row's profile
    with its default and interleaved fact changed -- answers, not a second
    lookup of the model's name."""
    import dataclasses

    from server.engine_rebuild import profile_reasoning as pr
    p = resolve(NEWEST_CLAUDE, {"provider": "anthropic", "model": NEWEST_CLAUDE})
    assert pr.effort_default(p) == "medium"
    assert pr.effort_default(dataclasses.replace(p, effort_default="low")) == "low"
    assert pr.effort_default(dataclasses.replace(p, effort_default="")) == "high"
    assert pr.interleaves_thinking(p) is True
    flipped = dataclasses.replace(p, thinking_adaptive=False, interleaved_beta_unneeded=True)
    assert pr.interleaves_thinking(flipped) is False
    assert pr.needs_interleaved_beta(flipped) is False
    assert pr.needs_interleaved_beta(dataclasses.replace(p, interleaved_beta_unneeded=False)) is True


def test_a_model_config_with_its_own_effort_default_answers():
    """modelcfgaxes (IMPROVEMENTS row 423): a ModelConfig (what
    roster_effort_default and resolve_request_effort pass) carries the
    profile's ``effort_default`` and ``interleaved_beta_unneeded``, filled by
    get_model_config, and a caller's changed config is what answers -- no
    second lookup of the model's name."""
    import dataclasses

    from server.engine_rebuild import profile_reasoning as pr
    cfg = get_model_config(NEWEST_CLAUDE)
    p = resolve(NEWEST_CLAUDE, {"provider": "anthropic", "model": NEWEST_CLAUDE})
    assert cfg.effort_default == p.effort_default == "medium"
    assert cfg.interleaved_beta_unneeded is p.interleaved_beta_unneeded
    assert pr.effort_default(cfg) == "medium"
    assert pr.effort_default(dataclasses.replace(cfg, effort_default="low")) == "low"
    # Through the entry the roster uses (roster_defaults reads this dict).
    assert roster_effort_options(cfg)["default"] == "medium"
    assert roster_effort_options(dataclasses.replace(cfg, effort_default="low"))["default"] == "low"
    before = pr.needs_interleaved_beta(cfg)
    flipped = dataclasses.replace(cfg, interleaved_beta_unneeded=not cfg.interleaved_beta_unneeded)
    assert pr.needs_interleaved_beta(flipped) is (not before)
    # The rows that answered before still answer the same through the config.
    assert pr.effort_default(get_model_config("claude-opus-5")) == "high"
    assert pr.needs_interleaved_beta(get_model_config("claude-opus-4-6")) is False
    assert pr.needs_interleaved_beta(get_model_config("claude-opus-4.5")) is True


def test_a_model_config_that_names_neither_axis_asks_the_profile_as_before():
    """A legacy ``ModelConfig(...)`` call that predates the two fields still
    builds; its defaults ("" and None) mean "ask the profile", so it answers
    exactly what the record-less profile says -- today's behaviour."""
    from server.engine_rebuild import profile_reasoning as pr
    from server.engine_rebuild.model_router import ModelConfig, Provider
    full = get_model_config(NEWEST_CLAUDE)
    legacy = ModelConfig(
        model_id=NEWEST_CLAUDE, provider=Provider.ANTHROPIC,
        max_output_tokens=full.max_output_tokens, supports_thinking=True,
        supports_vision=True, supports_effort=True,
        context_window=full.context_window, effort_tiers=full.effort_tiers)
    assert legacy.effort_default == "" and legacy.interleaved_beta_unneeded is None
    assert pr.effort_default(legacy) == pr.effort_default(full) == "medium"
    assert pr.needs_interleaved_beta(legacy) is pr.needs_interleaved_beta(full)
    assert pr.interleaves_thinking(legacy) is pr.interleaves_thinking(full)
    for mid in ("claude-opus-4-6", "claude-opus-4.5", "claude-haiku-4-5"):
        bare = ModelConfig(model_id=mid, provider=Provider.ANTHROPIC, max_output_tokens=1,
                           supports_thinking=True, supports_vision=True,
                           supports_effort=True, context_window=1)
        assert pr.needs_interleaved_beta(bare) is pr.needs_interleaved_beta(mid)
        assert pr.interleaves_thinking(bare) is pr.interleaves_thinking(mid)


def test_an_unknown_model_config_gets_the_floor():
    """A model with no row: the default is ``high`` and the interleaved beta
    is still sent, as before."""
    from server.engine_rebuild import profile_reasoning as pr
    cfg = get_model_config("acme-frontier-9-preview")
    assert cfg.effort_default == "" and cfg.interleaved_beta_unneeded is False
    assert pr.effort_default(cfg) == "high"
    assert pr.needs_interleaved_beta(cfg) is True
    assert pr.needs_interleaved_beta("acme-frontier-9-preview") is True
    assert pr.interleaves_thinking(cfg) is pr.interleaves_thinking("acme-frontier-9-preview")


def test_a_config_replaced_with_another_id_keeps_its_own_answers():
    """A config built for one model then given another id answers from the
    fields it carries (the config is the source of truth); with the fields
    cleared to "ask the profile" it asks the NEW id's profile."""
    import dataclasses

    from server.engine_rebuild import profile_reasoning as pr
    moved = dataclasses.replace(get_model_config(NEWEST_CLAUDE), model_id="claude-opus-5")
    assert pr.effort_default(moved) == "medium"
    asks = dataclasses.replace(moved, effort_default="", interleaved_beta_unneeded=None)
    assert pr.effort_default(asks) == "high"
    assert pr.needs_interleaved_beta(asks) is pr.needs_interleaved_beta("claude-opus-5")


def test_a_config_default_it_does_not_offer_falls_back():
    """A stated default outside the offered levels is not sent: ``high`` when
    offered, else the highest offered level below it (today's rule)."""
    import dataclasses

    from server.engine_rebuild import profile_reasoning as pr
    cfg = get_model_config(NEWEST_CLAUDE)
    odd = dataclasses.replace(cfg, effort_tiers=("low", "medium", "high"), effort_default="max")
    assert pr.effort_default(odd) == "high"
    no_high = dataclasses.replace(cfg, effort_tiers=("low", "medium"), effort_default="xhigh")
    assert pr.effort_default(no_high) == "medium"
    junk = dataclasses.replace(cfg, effort_default="hgih")
    assert pr.effort_default(junk) == "high"


def test_a_learned_effort_refusal_stops_offering_max():
    """F3: once the provider refused the effort field for a model (LEARNED
    clears effort_supported), takes_max is False and the picker drops max."""
    from server.engine_rebuild import profile_reasoning as pr
    from server.engine_rebuild.capabilities import learned
    assert pr.takes_max(get_model_config("claude-opus-6")) is True
    assert learned.record_denial("anthropic", "claude-opus-6", {"effort_supported": False})
    cfg = get_model_config("claude-opus-6")
    assert cfg.supports_effort is False
    assert "max" in cfg.effort_tiers  # the levels stay; the refusal is what answers
    assert pr.takes_max(cfg) is False
    assert is_max_effort_capable("claude-opus-6") is False


def test_every_claude_row_on_every_spelling_keeps_its_budget_under_its_cap():
    for (mid, bridge, ask), body in _wires(bare_on_vertex=True).items():
        if bridge != "vertex":
            continue
        budget, cap = _budget_and_cap(body)
        assert budget is None or cap is None or budget < cap, (mid, ask, budget, cap)


# ===========================================================================
# A new Claude model gets xhigh, max and its default from the newest row
# ===========================================================================

def _ctx(provider, model, ask):
    req = {"message": "hi", "provider": provider, "model": model, "api_key": "k-test"}
    if ask:
        req["effort_level"] = ask
    config, _key, err = parse_stream_request(req)
    assert not err, err
    return effortlib.probe_context(config)


def _anthropic_word(model, ask):
    return effortlib._read_anthropic(
        anthropic_stream._build_request_params(_ctx("anthropic", model, ask)))


def _vertex_body(model, ask):
    return json.loads(vertex_stream.serialize_request_body(_ctx("vertex", model, ask)))


@pytest.mark.parametrize("ask", ["low", "medium", "high", "xhigh", "max"])
def test_a_new_claude_model_gets_xhigh_and_max(ask):
    """An invented claude-opus-6 continues claude-opus-5-5 (ASSUMED): on the
    Anthropic route the asked word reaches output_config.effort -- xhigh as
    xhigh, max as max -- and the loop's own check does not refuse it."""
    assert _anthropic_word("claude-opus-6", ask) == ask
    assert effortlib.wire_refusal(_ctx("anthropic", "claude-opus-6", ask), ask) is None
    cfg = get_model_config("claude-opus-6")
    assert resolve_request_effort(ask, None, cfg) is _LEVELS[ask]


def test_a_new_claude_model_on_vertex_parses_the_level_and_builds_like_the_newest_row():
    """Vertex serves Claude through its Gemini-shaped body today (no
    output_config); the invented id keeps the asked level through the parser
    and its body is built exactly as the newest Claude row's."""
    for ask in ("xhigh", "max"):
        new = get_model_config(VERTEX_CLAUDE + "claude-opus-6")
        assert resolve_request_effort(ask, None, new) is _LEVELS[ask]
        assert _ctx("vertex", VERTEX_CLAUDE + "claude-opus-6", ask).effort_level is _LEVELS[ask]
        assert _vertex_body(VERTEX_CLAUDE + "claude-opus-6", ask) == \
            _vertex_body(VERTEX_CLAUDE + NEWEST_CLAUDE, ask)


def test_a_new_claude_model_offers_the_newest_rows_levels_and_default():
    """The roster and the chat picker offer what the newest row offers --
    xhigh and max -- and the default is the newest row's (medium)."""
    newest = MANIFEST[NEWEST_CLAUDE]["axes"]
    opts = roster_effort_options(get_model_config("claude-opus-6"))
    assert opts == {"wired": True, "levels": newest["effort_tiers"],
                    "default": newest["effort_default"]}
    assert opts["default"] == "medium"
    assert {"xhigh", "max"} <= set(opts["levels"])
    assert is_max_effort_capable("claude-opus-6") is True
    assert resolve_request_effort("", None, get_model_config("claude-opus-6")) is EffortLevel.MEDIUM


def test_a_brand_new_claude_name_gets_the_routes_levels_and_the_documented_default():
    """A new NAME continues no known line, so nothing is assumed; the
    Anthropic route's facts (copied from the newest row) give it the levels,
    and with no default of its own it runs at high -- the effort page's
    default on every model that supports effort except the rows that say
    otherwise."""
    cfg = get_model_config("claude-zephyr-9")
    assert tuple(cfg.effort_tiers) == tuple(MANIFEST[NEWEST_CLAUDE]["axes"]["effort_tiers"])
    assert resolve_request_effort("xhigh", None, cfg) is EffortLevel.XHIGH
    assert roster_effort_options(cfg)["default"] == "high"
    assert _anthropic_word("claude-zephyr-9", "xhigh") == "xhigh"
    assert _anthropic_word("claude-zephyr-9", "max") == "max"


# ===========================================================================
# Edge cases
# ===========================================================================

@pytest.mark.parametrize("row", ["claude-sonnet-5", "claude-fable-5-1", "claude-opus-4-7"])
def test_a_row_that_says_no_xhigh_gets_none(row):
    """A row whose levels do not list xhigh is never sent xhigh and never
    errors: the ask runs at the highest level it lists below xhigh."""
    cfg = get_model_config(row)
    assert "xhigh" not in cfg.effort_tiers
    assert "xhigh" not in roster_effort_options(cfg)["levels"]
    assert resolve_request_effort("xhigh", None, cfg) is EffortLevel.HIGH
    assert _anthropic_word(row, "xhigh") == "high"


def test_a_budget_row_asked_xhigh_gets_no_level():
    """A manual-budget row is not in the depth-control class: an xhigh ask
    is dropped, as before (its roster knob is not wired)."""
    cfg = get_model_config("claude-sonnet-4-6")
    assert resolve_request_effort("xhigh", None, cfg) is None
    assert resolve_request_effort("high", None, cfg) is EffortLevel.HIGH


def test_a_row_that_lists_no_levels_runs_at_the_four_the_roster_always_offered():
    """A depth-control model whose profile lists no levels (the catch-all
    Claude row) keeps the four levels and the high default."""
    cfg = get_model_config("claude-")
    if not effort_is_depth_control(cfg):
        pytest.skip("the catch-all row is not depth-control on this manifest")
    assert roster_effort_options(cfg) == {
        "wired": True, "levels": ["low", "medium", "high", "max"], "default": "high"}


def test_a_learned_refusal_of_the_effort_field_stops_sending_it():
    """The Anthropic retry learns a refused output_config.effort for a model
    with no row of its own; the next request sends no effort and nothing
    crashes, whatever level is asked."""
    from server.engine_rebuild.capabilities import learned
    assert _anthropic_word("claude-opus-6", "xhigh") == "xhigh"
    assert learned.record_denial("anthropic", "claude-opus-6", {"effort_supported": False})
    cfg = get_model_config("claude-opus-6")
    assert cfg.supports_effort is False
    for ask in ("xhigh", "max", "high"):
        assert get_effort_config(_LEVELS[ask], cfg.model_id, cfg) == {}
        assert _anthropic_word("claude-opus-6", ask) is None


@pytest.mark.parametrize("spelling", [VERTEX_CLAUDE + "claude-opus-5-5",
                                      "CLAUDE-OPUS-5-5-20260601", "claude-opus-5-5-20261101"])
def test_another_spelling_of_a_row_gets_the_same_levels(spelling):
    """Vertex's publisher path, upper case and a dated snapshot are the same
    model: the same levels, xhigh kept, the same interleaving. Max runs as
    max where the request carries the level (Anthropic's output_config); on
    Vertex's Gemini-shaped body it runs as HIGH, as on master (fix round 1,
    F1), so the picker there does not offer it."""
    cfg, row = get_model_config(spelling), get_model_config(NEWEST_CLAUDE)
    assert tuple(cfg.effort_tiers) == tuple(row.effort_tiers)
    assert resolve_request_effort("xhigh", None, cfg) is EffortLevel.XHIGH
    on_vertex = spelling.startswith(VERTEX_CLAUDE)
    assert is_max_effort_capable(spelling) is (not on_vertex)
    assert is_max_effort_capable(NEWEST_CLAUDE) is True
    assert supports_interleaved_thinking(spelling) is supports_interleaved_thinking(NEWEST_CLAUDE)


def test_a_bedrock_spelling_runs_at_the_floor_without_a_crash():
    """Bedrock's id shape resolves to no provider here and its route states
    no reasoning knob (reasonday-a), so it gets the floor: no level, no
    effort field, no max, no header -- and never a crash."""
    mid = "anthropic.claude-opus-5-5-v1:0"
    cfg = get_model_config(mid)
    assert resolve_request_effort("xhigh", None, cfg) is None
    assert get_effort_config(EffortLevel.MAX, mid, cfg) == {}
    assert is_max_effort_capable(mid) is False
    assert supports_interleaved_thinking(mid) is False


@pytest.mark.parametrize("mid", ["zz-unknown-model-1", "", "gpt-9-neverseen"])
def test_an_unknown_model_gets_the_floor_and_no_header(mid):
    """An id with no row -- unclaimed, or another provider's -- gets no
    interleaved header on the request its own config builds (an unclaimed id
    states no thinking; another provider's request carries no Anthropic beta),
    no max and no xhigh, and nothing crashes."""
    cfg = get_model_config(mid)
    ctx = HeaderContext(model=mid, provider=cfg.provider.value,
                        has_thinking=cfg.supports_thinking)
    assert INTERLEAVED_THINKING_HEADER not in assemble_beta_headers(ctx)
    assert supports_interleaved_thinking(mid) is False
    assert is_max_effort_capable(mid) is False
    assert resolve_request_effort("xhigh", None, cfg) is None


@pytest.mark.parametrize("mid", ["claude-opus-4-1-20250805", "claude-3-7-sonnet-20250219"])
def test_a_claude_id_with_no_row_keeps_the_interleaved_header_on_manual_thinking(mid):
    """The floor keeps sending the beta with manual thinking (the API ignores
    it where unneeded), so an older Claude id with no row of its own still
    interleaves as it did; an adaptive request never carries it."""
    manual = HeaderContext(model=mid, provider="anthropic", has_thinking=True)
    assert INTERLEAVED_THINKING_HEADER in assemble_beta_headers(manual)
    adaptive = HeaderContext(model=mid, provider="anthropic", has_thinking=True,
                             thinking_adaptive=True)
    assert INTERLEAVED_THINKING_HEADER not in assemble_beta_headers(adaptive)


def test_the_persons_saved_level_and_the_request_still_win():
    """Settings' saved level (the roster knob) wins over the default; the
    request's own level wins over both."""
    cfg = get_model_config("claude-opus-6")
    assert resolve_request_effort("", {"reasoning_effort": "low"}, cfg) is EffortLevel.LOW
    assert resolve_request_effort("", {"reasoning_effort": "xhigh"}, cfg) is EffortLevel.XHIGH
    assert resolve_request_effort("max", {"reasoning_effort": "low"}, cfg) is EffortLevel.MAX


def test_max_is_not_cut_to_high_for_a_model_that_lists_max():
    """On Anthropic direct (the plain id: the request carries the level) the
    provider resolver keeps MAX for a budget row whose levels list it -- the
    MAX tier's budget, not HIGH's. On the Vertex spelling, as on master, MAX
    runs as HIGH. Gemini rows list none, so MAX still becomes their HIGH."""
    direct = get_model_config("claude-opus-4-6")
    assert direct.thinking_budget_control and "max" in direct.effort_tiers
    at_max = resolve_effort_for_provider(EffortLevel.MAX, direct)
    at_high = resolve_effort_for_provider(EffortLevel.HIGH, direct)
    # MAX is its own, larger budget -- not HIGH's, and not an empty answer
    assert at_max["thinking"]["budget_tokens"] > at_high["thinking"]["budget_tokens"] > 0
    for row in ("claude-opus-4-6", "claude-opus-6"):
        vertex = get_model_config(VERTEX_CLAUDE + row)
        assert resolve_effort_for_provider(EffortLevel.MAX, vertex) == \
            resolve_effort_for_provider(EffortLevel.HIGH, vertex)
    gemini = get_model_config("gemini-4-argon")
    assert resolve_effort_for_provider(EffortLevel.MAX, gemini) == \
        resolve_effort_for_provider(EffortLevel.HIGH, gemini)


# ===========================================================================
# The OpenAI rows the review named, and the allow-list
# ===========================================================================

@pytest.mark.parametrize("row", ["gpt-5-mini", "gpt-5-search"])
def test_gpt_5_mini_gets_minimal_again(row):
    """gpt-5-mini and gpt-5-search lost ``minimal`` when it became a profile
    fact (reasonday-c), because their rows listed no levels; they list the
    gpt-5 family's levels now."""
    from server.engine_rebuild.effort_system import _resolve_openai
    cfg = get_model_config(row)
    assert "minimal" in cfg.effort_tiers
    assert _resolve_openai(EffortLevel.MINIMAL, cfg) == {"reasoning_effort": "minimal"}


def test_the_o1_mini_row_cites_its_source():
    note = MANIFEST["o1-mini"]["note"]
    assert "fdd45f652" in note and "2026-11-17" in note


_GONE = {
    ("server/engine_rebuild/effort_system.py", "<module>:_EFFORT_CAPABLE_PREFIXES",
     "claude-opus-4"),
    ("server/engine_rebuild/effort_system.py", "<module>:_EFFORT_CAPABLE_PREFIXES",
     "claude-sonnet-4"),
    ("server/engine_rebuild/effort_system.py", "<module>:_MAX_EFFORT_CAPABLE_PREFIXES",
     "claude-opus-4"),
    ("server/engine_rebuild/effort_system.py", "<module>:_DOCUMENTED_DEFAULT_EFFORT",
     "claude-opus-5-5"),
    ("server/engine_rebuild/effort_system.py", "<module>:_XHIGH_DOCUMENTED", "claude-opus-5"),
    ("server/engine_rebuild/effort_system.py", "<module>:_XHIGH_DOCUMENTED", "claude-opus-5-5"),
    *{("server/engine_rebuild/api_headers.py", "<module>:_GA_THINKING_MODEL_PREFIXES", t)
      for t in ("claude-haiku-4-5", "claude-haiku-4.5", "claude-opus-4-6", "claude-opus-4-7",
                "claude-opus-4.6", "claude-opus-4.7", "claude-sonnet-4-6", "claude-sonnet-4.6")},
    *{("server/engine_rebuild/thinking_config.py", "<module>:_INTERLEAVED_CAPABLE_PREFIXES", t)
      for t in ("claude-haiku-4", "claude-opus-4", "claude-sonnet-4")},
}


def test_the_allow_list_lost_exactly_the_seventeen():
    assert len(_GONE) == 17
    entries = json.loads(ALLOWED.read_text(encoding="utf-8"))
    entries = entries["entries"] if isinstance(entries, dict) else entries
    left = {(e["file"], e["scope"], e["text"]) for e in entries}
    assert not (_GONE & left)
    three = {f for f, _s, _t in _GONE}
    assert not [e for e in entries if e["file"] in three]
