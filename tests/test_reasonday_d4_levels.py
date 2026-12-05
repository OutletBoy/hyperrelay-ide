"""reasonday-d4 -- the Agent screen offers every model's own levels, and a chat runs at the one saved.

Plan: docs/PLANS/rebuild-engine/2026-11-18-reasonday-d4-the-agent-screen-offers-every-models-own-levels.md
Dispatch: docs/superpowers/dispatch-queue/2026-11-18-reasonday-d4-implement.md

What a person sees: Settings > Model & providers > Edit <agent> > "Defaults for <model>" offers the
levels the model takes, in its own words, for every provider (it said "Coming soon" for every model
but Claude), and a new chat with that agent thinks at the level the panel marks or the person saved.

The server half reads the real route, the real request parser and each provider's real request
builder (no network, no model call). The page half runs roster-defaults.js under node with a small
DOM stand-in. Every capability read in this file sees only pytest's tmp_path.
Run: py -m pytest tests/test_reasonday_d4_levels.py -v
"""
from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PANEL_JS = ROOT / "js" / "components" / "settings" / "roster-defaults.js"

SONNET_5 = ("anthropic", "claude-sonnet-5")
OPUS_55 = ("anthropic", "claude-opus-5-5")
HYDROGEN = ("google", "gemini-4-hydrogen")
CARBON = ("google", "gemini-4-carbon")
STUDIO_FLASH = ("google", "gemini-3.5-flash")
VERTEX_FLASH = ("vertex", "publishers/google/models/gemini-3.8-flash")
GPT = ("openai", "gpt-5.6-luna")
GROK = ("xai", "grok-4.5")
DEEPSEEK = ("deepseek", "deepseek-reasoner")

EVERY_PROVIDER = [SONNET_5, OPUS_55, HYDROGEN, STUDIO_FLASH, VERTEX_FLASH, GPT, GROK]


@pytest.fixture(autouse=True)
def _clean_env(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for var in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_DISABLE_THINKING",
                "HYPERRELAY_ALWAYS_ENABLE_EFFORT", "HYPERRELAY_MAX_THINKING_TOKENS"):
        monkeypatch.delenv(var, raising=False)
    from server.engine_rebuild.capabilities import learned
    learned._READ_CACHE.clear()
    yield
    learned._READ_CACHE.clear()


# ---------------------------------------------------------------- helpers

def _offer(pm):
    """What the panel is served for one (provider, model): the real route's function."""
    from server.engine_rebuild.roster_defaults import roster_defaults_for
    return roster_defaults_for(*pm)["effort"]


def _parse(monkeypatch, pm, parameters, **body):
    """The real parse_stream_request for an agent saved with *parameters*."""
    import server.routes.stream_request_parser as parser_mod

    provider, model = pm
    record = {"provider": provider, "model": model, "api_key": "sk-test-fake"}
    if provider == "vertex":
        record["vertex_project"] = "proj-test"
    if parameters is not None:
        record["parameters"] = parameters
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    data = {"message": "hi", "api_key": "sk-test-fake"}
    data.update(body)
    config, api_key, err = parser_mod.parse_stream_request(data)
    assert err is None, err
    return config, api_key


def _level(monkeypatch, pm, parameters, **body):
    level = _parse(monkeypatch, pm, parameters, **body)[0].effort_level
    return None if level is None else level.value


def _wire(monkeypatch, pm, parameters, **body):
    """The reasoning field the provider's own request builder writes."""
    from server.engine_rebuild.agent_loop import _build_turn_context

    config, api_key = _parse(monkeypatch, pm, parameters, **body)
    ctx = _build_turn_context(dataclasses.replace(config, api_key=api_key, enabled_tools=()),
                              system_blocks=())
    provider = pm[0]
    if provider == "anthropic":
        from server.engine_rebuild.anthropic_stream import _build_request_params
        return _build_request_params(ctx).get("output_config")
    if provider == "google":
        from server.engine_rebuild.google_stream import _build_request_params
        cfg = _build_request_params(ctx)["config"].thinking_config
        level = getattr(cfg, "thinking_level", None) if cfg is not None else None
        return None if level is None else str(getattr(level, "value", level)).lower()
    if provider == "vertex":
        from server.engine_rebuild.vertex_stream import _build_request_body
        cfg = _build_request_body(ctx).get("generationConfig", {}).get("thinkingConfig") or {}
        return str(cfg.get("thinkingLevel", "")).lower() or None
    if provider == "openai":
        from server.engine_rebuild.responses_stream import _build_responses_payload
        return (_build_responses_payload(ctx).get("reasoning") or {}).get("effort")
    if provider == "xai":
        from server.engine_rebuild.xai_stream import _build_payload
        return _build_payload(ctx).get("reasoning_effort")
    if provider == "deepseek":
        from server.engine_rebuild.deepseek_stream import _build_payload
        payload = _build_payload(ctx)
        return {k: v for k, v in payload.items() if "reason" in k or "think" in k} or None
    raise AssertionError(provider)


def _key(offer):
    return offer.get("key", "reasoning_effort")


# ---------------------------------------------------------------- D1: one reader for the panel

def test_every_provider_offers_its_own_levels():
    """The route the panel reads answers each model's own words (the RED: every non-Claude
    model answered wired False, no levels)."""
    # carbonrow: Hydrogen has its own row now (levels to xhigh, default high).
    assert _offer(HYDROGEN) == {"wired": True, "levels": ["low", "medium", "high", "xhigh"],
                                "default": "high", "key": "thinking_level"}
    assert _offer(VERTEX_FLASH) == {"wired": True, "levels": ["minimal", "low", "medium", "high"],
                                    "default": "medium", "key": "thinking_level"}
    # GPT's own list is none / low / medium / high / xhigh; "none" is not offered: the
    # request's level has no "none" (EffortLevel), so the request could not carry it.
    assert _offer(GPT) == {"wired": True, "levels": ["low", "medium", "high", "xhigh"],
                           "default": "medium", "key": "reasoning_effort"}
    assert _offer(GROK) == {"wired": True, "levels": ["low", "medium", "high", "xhigh"],
                            "default": "medium", "key": "reasoning_effort"}
    # Claude: exactly as before this job.
    assert _offer(SONNET_5) == {"wired": True, "levels": ["low", "medium", "high", "max"], "default": "high"}


def test_panel_reads_the_capability_routes_levels():
    """One fact, one reader: the panel's levels are the per-agent capability route's levels."""
    from server.engine_rebuild.agent_capabilities import preview_capabilities

    for pm in (HYDROGEN, VERTEX_FLASH, GPT, GROK):
        cap = preview_capabilities(*pm)
        offer = _offer(pm)
        if offer["key"] == "thinking_level":
            assert offer["levels"] == cap["thinking_levels"], pm
            assert offer["default"] == cap["thinking_level_default"], pm
        else:
            assert offer["levels"] == [w for w in cap["effort_levels"] if w != "none"], pm
            assert offer["default"] == cap["effort_default"], pm


def test_panel_default_is_request_default(monkeypatch):
    """The level the panel marks is the level an unsaved new chat runs at -- every provider."""
    for pm in EVERY_PROVIDER:
        offer = _offer(pm)
        assert offer["wired"] is True, pm
        assert _level(monkeypatch, pm, {}) == offer["default"], pm


def test_unsaved_runs_at_profile_default(monkeypatch):
    """Nothing saved (or an empty word) -> the model's own default, sent on the wire."""
    assert _level(monkeypatch, GPT, {}) == "medium"
    assert _level(monkeypatch, GROK, {"reasoning_effort": ""}) == "medium"
    assert _level(monkeypatch, HYDROGEN, {"thinking_level": ""}) == "high"  # its row (carbonrow)
    assert _wire(monkeypatch, GROK, {}) == "medium"      # was "low": the budget guess
    assert _wire(monkeypatch, HYDROGEN, {}) == "high"  # its row's default (carbonrow)
    # Not a roster agent (no saved parameters at all): unchanged, the old no-ask path.
    assert _level(monkeypatch, GPT, None) is None


def test_bad_saved_level_falls_to_default(monkeypatch):
    for bad in (7, ["high"], {"level": "high"}, None, True):
        assert _level(monkeypatch, GPT, {"reasoning_effort": bad}) == "medium", bad
        assert _level(monkeypatch, HYDROGEN, {"thinking_level": bad}) == "high", bad


def test_unoffered_saved_level_falls_to_default(monkeypatch):
    # carbonrow: Hydrogen offers xhigh now; minimal is the word it does not take.
    assert _level(monkeypatch, HYDROGEN, {"thinking_level": "minimal"}) == "high"
    assert _level(monkeypatch, HYDROGEN, {"reasoning_effort": "minimal"}) == "high"
    assert _level(monkeypatch, GPT, {"reasoning_effort": "none"}) == "medium"
    assert _level(monkeypatch, GPT, {"reasoning_effort": "max"}) == "medium"
    # Claude, unchanged: a word it does not take never reaches its request.
    assert _level(monkeypatch, SONNET_5, {"reasoning_effort": "minimal"}) == "high"
    assert _wire(monkeypatch, SONNET_5, {"reasoning_effort": "minimal"}) == {"effort": "high"}
    # A request body "minimal" for a model that does not offer it is not a level (as before).
    assert _level(monkeypatch, SONNET_5, {}, effort_level="minimal") is None


def test_model_change_drops_unoffered_word(monkeypatch):
    """Saved on a Gemini (minimal), the agent now runs GPT: minimal is not GPT's -> default.
    The Gemini-only key is not read for a model whose levels are effort words."""
    assert _level(monkeypatch, GPT, {"reasoning_effort": "minimal"}) == "medium"
    assert _level(monkeypatch, GPT, {"thinking_level": "low"}) == "medium"
    # ... and the other way: GPT's xhigh saved, the agent now runs a Gemini.
    assert _level(monkeypatch, VERTEX_FLASH, {"reasoning_effort": "xhigh"}) == "medium"


def test_new_key_wins_over_old(monkeypatch):
    """A Google agent: the older thinking_level is read as the saved word; when both are
    saved, reasoning_effort wins. Read only -- the record is not rewritten."""
    assert _level(monkeypatch, HYDROGEN, {"thinking_level": "high"}) == "high"
    assert _level(monkeypatch, VERTEX_FLASH, {"thinking_level": "low"}) == "low"
    params = {"reasoning_effort": "low", "thinking_level": "high"}
    assert _level(monkeypatch, HYDROGEN, params) == "low"
    assert params == {"reasoning_effort": "low", "thinking_level": "high"}


def test_old_gemini_agent_runs_at_its_saved_high(monkeypatch):
    """An agent saved before this job with thinking_level high runs at high (the panel shows
    High: test_panel_marks_the_saved_old_key)."""
    assert _wire(monkeypatch, HYDROGEN, {"thinking_level": "high"}) == "high"
    assert _wire(monkeypatch, VERTEX_FLASH, {"thinking_level": "high"}) == "high"


def test_body_level_still_wins(monkeypatch):
    assert _level(monkeypatch, GPT, {"reasoning_effort": "low"}, effort_level="high") == "high"
    assert _level(monkeypatch, HYDROGEN, {"thinking_level": "low"}, effort_level="high") == "high"


def test_unknown_model_floor_control(monkeypatch):
    local = ("openai", "my-local-model")
    assert _offer(local) == {"wired": False, "levels": [], "default": None, "reason": "none"}
    assert _level(monkeypatch, ("ollama", "my-local-model"), {"reasoning_effort": "high"}) is None


def test_no_levels_says_no_setting(monkeypatch):
    """A model whose profile names no level knob (DeepSeek's reasoner reasons on its own)."""
    assert _offer(DEEPSEEK) == {"wired": False, "levels": [], "default": None, "reason": "none"}
    assert _level(monkeypatch, DEEPSEEK, {"reasoning_effort": "high"}) is None
    assert _wire(monkeypatch, DEEPSEEK, {"reasoning_effort": "high"}) is None


def test_budget_only_models_say_so(monkeypatch):
    """A model thought of by a token budget, not a level, says so -- never 'no thinking
    setting' (Gemini 2.5; a Claude with a manual budget, whose request is unchanged)."""
    assert _offer(("google", "gemini-2.5-flash"))["reason"] == "budget"
    assert _offer(("anthropic", "claude-opus-4-6"))["reason"] == "budget"
    # negative: grok-4 reasons on its own -- no budget is sent, so it has no setting
    assert _offer(("xai", "grok-4"))["reason"] == "none"
    assert _level(monkeypatch, ("anthropic", "claude-sonnet-4-5"), {"reasoning_effort": "low"}) is None


def test_invented_models_get_their_levels():
    """A new model of a known family offers its line's levels the day it ships."""
    for pm in (("google", "gemini-5-x"), ("openai", "gpt-6"), ("xai", "grok-5"),
               ("anthropic", "claude-opus-6")):
        offer = _offer(pm)
        assert offer["wired"] is True and len(offer["levels"]) >= 3, (pm, offer)
        assert offer["default"] in offer["levels"], pm


def test_hydrogen_and_carbon_offer_levels():
    # carbonrow: each from its own row (Google's model pages, read 2026-11-18).
    assert _offer(HYDROGEN)["levels"] == ["low", "medium", "high", "xhigh"]
    assert _offer(CARBON)["levels"] == ["low", "medium", "high"]


def test_learned_refusal_offers_none(monkeypatch):
    """The provider refused the level field for this model (reasonday-b): the panel says so and
    offers none, and the request sends no level."""
    from server.engine_rebuild.capabilities import learned

    pm = ("google", "gemini-5-argon")
    assert _offer(pm)["wired"] is True
    assert learned.record_denial("google", pm[1], {"thinking_levels": ()}) is True
    learned._READ_CACHE.clear()
    assert _offer(pm) == {"wired": False, "levels": [], "default": None, "reason": "refused"}
    assert _level(monkeypatch, pm, {"thinking_level": "high"}) is None


def test_profile_error_unloaded(monkeypatch):
    """The profile reader fails: the route answers an error, which the page shows as
    'could not be loaded' (test_panel_unloaded_words)."""
    import server.engine_rebuild.roster_defaults as rd
    import server.routes.engine_rebuild_agent_capabilities as route

    sent = {}

    def boom(_config):
        raise RuntimeError("profile reader failed")

    monkeypatch.setattr(rd, "carried_levels", boom)
    monkeypatch.setattr(route, "send_json_response",
                        lambda handler, payload, status=200: sent.update(status=status))
    q = {"provider": ["google"], "model": ["gemini-4-hydrogen"]}
    assert route.handle_get(object(), route._PREFIX + "roster-defaults", q) is True
    assert sent["status"] == 500


def test_custom_endpoint_keeps_the_responses_rule(monkeypatch):
    """A custom OpenAI-compatible endpoint (its declared tiers, as responseseffort reads them):
    a body level reaches the wire as before; with nothing asked, no level is invented."""
    import server.routes.stream_request_parser as parser_mod
    from server.engine_rebuild.agent_loop import _build_turn_context
    from server.engine_rebuild.responses_stream import _build_responses_payload

    record = {"provider": "openai", "model": "my-deployment", "api_key": "sk-test-fake",
              "base_url": "https://example.invalid/openai/v1", "parameters": {},
              "capability_overrides": {"effort_tiers": ["low", "medium", "high"]}}
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    for asked, want in (("low", "low"), (None, None)):
        data = {"message": "hi", "api_key": "sk-test-fake"}
        if asked:
            data["effort_level"] = asked
        config, key, err = parser_mod.parse_stream_request(data)
        assert err is None, err
        ctx = _build_turn_context(dataclasses.replace(config, api_key=key, enabled_tools=()),
                                  system_blocks=())
        assert (_build_responses_payload(ctx).get("reasoning") or {}).get("effort") == want


def test_saved_words_survive_the_server_whitelist(tmp_path):
    """What the panel saves is what the agent store keeps (Grok's medium and xhigh were turned
    into 'regular'; OpenAI's minimal into 'none'; a Gemini's minimal is kept)."""
    from server.agent_manager import AgentManager

    mgr = AgentManager(str(tmp_path))
    for word in ("low", "medium", "high", "xhigh"):
        assert mgr._validate_parameters({"reasoning_effort": word}, "xai", "grok-4.5")["reasoning_effort"] == word
    assert mgr._validate_parameters({"reasoning_effort": "minimal"}, "openai", "gpt-5")["reasoning_effort"] == "minimal"
    assert mgr._validate_parameters({"thinking_level": "minimal"}, "vertex", VERTEX_FLASH[1])["thinking_level"] == "minimal"
    # negatives: nonsense is still refused
    assert mgr._validate_parameters({"reasoning_effort": "ultra"}, "xai", "grok-4.5")["reasoning_effort"] == "regular"
    assert mgr._validate_parameters({"reasoning_effort": "ultra"}, "openai", "gpt-5")["reasoning_effort"] == "none"


# ---------------------------------------------------------------- D4: the proof on the wire

@pytest.mark.parametrize("pm,saved,field", [
    (SONNET_5, {"reasoning_effort": "low"}, {"effort": "low"}),
    (STUDIO_FLASH, {"thinking_level": "low"}, "low"),        # was HIGH: a budget round trip
    (STUDIO_FLASH, {"thinking_level": "minimal"}, "minimal"),
    (HYDROGEN, {"thinking_level": "high"}, "high"),
    (VERTEX_FLASH, {"thinking_level": "minimal"}, "minimal"),
    (VERTEX_FLASH, {"thinking_level": "low"}, "low"),
    (GPT, {"reasoning_effort": "low"}, "low"),
    (GPT, {"reasoning_effort": "xhigh"}, "xhigh"),
    (GROK, {"reasoning_effort": "medium"}, "medium"),
    (GROK, {"reasoning_effort": "xhigh"}, "xhigh"),
])
def test_saved_level_reaches_the_wire(monkeypatch, pm, saved, field):
    assert _wire(monkeypatch, pm, saved) == field


def test_every_offered_level_reaches_the_wire(monkeypatch):
    """No level is offered that the request does not carry, for every provider."""
    for pm in EVERY_PROVIDER:
        offer = _offer(pm)
        assert offer["levels"], pm
        for word in offer["levels"]:
            got = _wire(monkeypatch, pm, {_key(offer): word})
            want = {"effort": word} if pm[0] == "anthropic" else word
            assert got == want, (pm, word, got)


# ---------------------------------------------------------------- D3: the panel words (node)

_DOM = r"""
class N {
  constructor(tag) { this.tagName = tag; this.attrs = {}; this.children = []; this.listeners = {};
                     this.className = ''; this.hidden = false; this._text = ''; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this._text = String(v == null ? '' : v); this.children = []; }
  all() { return [this].concat(...this.children.map((c) => c.all())); }
  matches(sel) {
    let m = /^\.([\w-]+)$/.exec(sel);
    if (m) return this.className.split(/\s+/).includes(m[1]);
    m = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(sel);
    if (m) return m[2] === undefined ? m[1] in this.attrs : this.attrs[m[1]] === m[2];
    throw new Error('selector not supported: ' + sel);
  }
  querySelectorAll(sel) { return this.all().slice(1).filter((n) => n.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  click() { (this.listeners.click || []).forEach((f) => f({ preventDefault() {} })); }
}
globalThis.window = globalThis;
globalThis.document = { createElement: (t) => new N(t), getElementById: () => null,
                        body: new N('body'), documentElement: new N('html') };
globalThis.N = N;
"""


def _node_run(tmp_path, body: str) -> dict:
    node = shutil.which("node")
    assert node, "node is not on PATH, so the panel half of reasonday-d4 is never run. Not a skip."
    script = tmp_path / "panel_probe.mjs"
    script.write_text(_DOM + "\nconst mod = await import(" + json.dumps(PANEL_JS.as_uri()) + ");\n"
                      + body, encoding="utf-8")
    done = subprocess.run([node, str(script)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=60, cwd=str(tmp_path))
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


_PAINT = r"""
function paint(values, defaults) {
  const row = new N('div');
  mod.paintEffort(row, values, defaults);
  const out = {};
  if (row._hrRead) row._hrRead(out);
  const btns = row.querySelectorAll('[data-effort-level]');
  return { text: row.textContent, levels: btns.map((b) => b.getAttribute('data-effort-level')),
           labels: btns.map((b) => b.textContent),
           checked: btns.filter((b) => b.getAttribute('aria-checked') === 'true')
                        .map((b) => b.getAttribute('data-effort-level')),
           marked: btns.filter((b) => b.getAttribute('data-effort-default') === '1')
                       .map((b) => b.getAttribute('data-effort-level')),
           saved: out, row };
}
"""


def test_panel_labels(tmp_path):
    """Each provider's own words, Minimal labelled; the default marked; a pick saves under the
    key the server named (a Gemini's thinking_level, the key its chat-box chips write)."""
    offer = {"wired": True, "levels": ["minimal", "low", "medium", "high"], "default": "medium",
             "key": "thinking_level"}
    got = _node_run(tmp_path, _PAINT + r"""
const p = paint({}, { display_name: 'Gemini 3.8 Flash', effort: %s });
p.row.querySelector('[data-effort-level="minimal"]').click();
const out = {}; p.row._hrRead(out);
console.log(JSON.stringify({ labels: p.labels, marked: p.marked, checked: p.checked,
                             untouched: p.saved, picked: out,
                             coming: p.text.includes('Coming soon'),
                             pill: p.text.includes('Default for Gemini 3.8 Flash: Medium') }));
""" % json.dumps(offer))
    assert got["labels"] == ["Minimal", "Low", "Medium", "High"]
    assert got["marked"] == ["medium"] and got["checked"] == ["medium"]
    assert got["untouched"] == {}  # follows the model: nothing written (undefined drops the key)
    assert got["picked"] == {"thinking_level": "minimal"}
    assert got["coming"] is False and got["pill"] is True


def test_panel_marks_the_saved_old_key(tmp_path):
    offer = {"wired": True, "levels": ["low", "medium", "high"], "default": "medium",
             "key": "thinking_level"}
    got = _node_run(tmp_path, _PAINT + r"""
const a = paint({ thinking_level: 'high' }, { effort: %s });
const b = paint({ thinking_level: 'high', reasoning_effort: 'low' }, { effort: %s });
console.log(JSON.stringify({ a: a.checked, b: b.checked }));
""" % (json.dumps(offer), json.dumps(offer)))
    assert got == {"a": ["high"], "b": ["low"]}  # reasoning_effort wins, as the request reads it


def test_no_levels_panel_words(tmp_path):
    got = _node_run(tmp_path, _PAINT + r"""
const none = paint({}, { effort: { wired: false, levels: [], default: null, reason: 'none' } });
const budget = paint({}, { effort: { wired: false, levels: [], default: null, reason: 'budget' } });
const refused = paint({}, { effort: { wired: false, levels: [], default: null, reason: 'refused' } });
const old = paint({}, { effort: { wired: false, levels: [], default: null } });
console.log(JSON.stringify({ none: none.text, budget: budget.text, refused: refused.text,
                             old: old.text, saved: [none.saved, budget.saved, refused.saved] }));
""")
    assert "This model has no thinking setting." in got["none"]
    assert "budget" in got["budget"] and "no thinking setting" not in got["budget"]
    assert "refused" in got["refused"]
    assert "This model has no thinking setting." in got["old"]
    for text in (got["none"], got["budget"], got["refused"], got["old"]):
        assert "Coming soon" not in text
    assert got["saved"] == [{}, {}, {}]  # nothing is written for a model with no levels


def test_panel_unloaded_words(tmp_path):
    got = _node_run(tmp_path, _PAINT + r"""
const p = paint({ reasoning_effort: 'high' }, null);
console.log(JSON.stringify({ text: p.text, saved: p.saved }));
""")
    assert "could not be loaded" in got["text"] and got["saved"] == {}


def test_reload_rereads_the_route(tmp_path):
    """A reload while the panel is open asks the route again (no stale copy is kept)."""
    got = _node_run(tmp_path, r"""
let calls = 0;
globalThis.fetch = async () => { calls += 1; return { ok: true, json: async () => ({ n: calls }) }; };
const a = await mod.fetchRosterDefaults('google', 'gemini-4-hydrogen');
const b = await mod.fetchRosterDefaults('google', 'gemini-4-hydrogen');
console.log(JSON.stringify({ calls, a: a.n, b: b.n }));
""")
    assert got == {"calls": 2, "a": 1, "b": 2}


# ---------------------------------------------------------------- fix round 1 (the Claude spec review)

def _studio_thinking_config(monkeypatch, pm, parameters, **body):
    """AI Studio's whole thinking_config as its own builder writes it (None = no thinking sent)."""
    from server.engine_rebuild.agent_loop import _build_turn_context
    from server.engine_rebuild.google_stream import _build_request_params

    config, api_key = _parse(monkeypatch, pm, parameters, **body)
    ctx = _build_turn_context(dataclasses.replace(config, api_key=api_key, enabled_tools=()),
                              system_blocks=())
    return _build_request_params(ctx)["config"].thinking_config


@pytest.mark.parametrize("saved", [{}, {"reasoning_effort": "high"}, {"thinking_level": "low"}])
def test_disable_thinking_switch_wins(monkeypatch, saved):
    """E1: HYPERRELAY_DISABLE_THINKING=1 sends no level on any non-Claude provider, saved word
    or none (the roster's new default never turns thinking on under the switch); Claude as before."""
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    from server.engine_rebuild.roster_defaults import carried_levels, roster_saved_level
    from server.engine_rebuild.model_router import get_model_config

    for pm in (HYDROGEN, STUDIO_FLASH):
        assert _studio_thinking_config(monkeypatch, pm, saved) is None, pm
    assert _wire(monkeypatch, VERTEX_FLASH, saved) is None
    assert _wire(monkeypatch, GPT, saved) is None
    assert _wire(monkeypatch, GROK, saved) is None
    assert _level(monkeypatch, GROK, saved) is None
    cfg = get_model_config(GROK[1])
    assert carried_levels(cfg)["levels"]  # the model still offers levels: the switch decides
    assert roster_saved_level(saved, cfg) is None
    # Claude: the same answer as with the switch off (its own path, untouched by this round).
    claude_on = _wire(monkeypatch, SONNET_5, saved)
    monkeypatch.delenv("HYPERRELAY_DISABLE_THINKING")
    assert claude_on == _wire(monkeypatch, SONNET_5, saved)
    if not saved:
        assert claude_on == {"effort": "high"}


def test_disable_thinking_switch_wins_on_studio_declared_word(monkeypatch):
    """E1, the AI Studio bridge's own guard (the second line, as on Vertex): a body level
    the profile declares is not sent as a word while the switch is on."""
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    from server.engine_rebuild.agent_loop import _build_turn_context
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.google_stream import _build_request_params

    for pm in (HYDROGEN, ("google", "gemini-2.5-flash")):  # a level model and a budget model
        config, api_key = _parse(monkeypatch, pm, {})
        ctx = _build_turn_context(dataclasses.replace(config, api_key=api_key, enabled_tools=(),
                                                      effort_level=EffortLevel.HIGH), system_blocks=())
        assert _build_request_params(ctx)["config"].thinking_config is None, pm


def test_keyless_provider_offers_no_levels(monkeypatch):
    """E2: a keyless provider's model detected as OpenAI (ollama / lmstudio gpt-oss) is not
    wired and its request carries no level -- the panel never offers what the request drops."""
    for pm in (("ollama", "gpt-oss:20b"), ("lmstudio", "gpt-oss-20b")):
        offer = _offer(pm)
        assert offer["wired"] is False and offer["levels"] == [] and offer["default"] is None, pm
        assert offer["reason"] == "none", pm
