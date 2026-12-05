"""settingslift S5 -- a model's defaults: effort (C14), Longest reply, the rows (C7).

Plan: docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-settingslift-s5-implement.md
Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md (C7, C14, F11)

What a person sees when they open a model in Settings > Model & providers:

* a panel titled "Defaults for <model name>" with one plain line saying these
  set NEW chats (the chat box keeps its own live controls);
* Effort as a segmented control whose marked default follows the model
  (Opus 5.5 = Medium, the vendor's documented default; others High), offering
  the levels the provider lists -- five where it lists five -- and no cost
  chip, because no provider page publishes a figure to cite;
* Longest reply: Automatic (the default), Max (the model's own limit, said in
  words) or a number -- and a number really reaches the request the bridge
  builds (tested at the wire below, both polarities);
* the rare knobs folded under More options; every knob the Rebuild engine does
  not read yet says Coming soon instead of pretending (the affordance rule);
  the old "System-prompt override" knob is retired (aimakeup b2: its words are the
  make-up panel's System prompt layer; the edit dialog points there).

Server half: plain pytest. Browser half: the real server on a port the PC
picks, real Chromium, real mouse clicks, the in-page fake roster (no roster
file, no key). Run: py -m pytest tests/settings_redesign/test_roster_defaults.py -v
"""
from __future__ import annotations

import json
import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))

from server.engine_rebuild.effort_system import EffortLevel  # noqa: E402
from server.engine_rebuild.model_router import get_model_config  # noqa: E402

OPUS_55 = "claude-opus-5-5"
FABLE_51 = "claude-fable-5-1"
SONNET_5 = "claude-sonnet-5"
GPT = "gpt-5.2"


@pytest.fixture(autouse=True)
def _temp_relay(tmp_path, monkeypatch):
    """Capability reads in this process never see this machine's relay/ folder."""
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))


# ===================================================================
# Effort: the default follows the model, the levels follow the provider
# ===================================================================

def test_effort_default_follows_the_model():
    from server.engine_rebuild.effort_system import roster_effort_options

    assert roster_effort_options(get_model_config(OPUS_55))["default"] == "medium"
    assert roster_effort_options(get_model_config(FABLE_51))["default"] == "high"
    assert roster_effort_options(get_model_config(SONNET_5))["default"] == "high"


def test_opus_55_offers_the_five_levels_the_provider_lists():
    from server.engine_rebuild.effort_system import roster_effort_options

    opts = roster_effort_options(get_model_config(OPUS_55))
    assert opts["wired"] is True
    assert opts["levels"] == ["low", "medium", "high", "xhigh", "max"]


def test_negative_a_model_without_a_documented_xhigh_is_not_offered_it():
    from server.engine_rebuild.effort_system import roster_effort_options

    opts = roster_effort_options(get_model_config(SONNET_5))
    assert opts["wired"] is True
    assert "xhigh" not in opts["levels"]
    assert opts["levels"] == ["low", "medium", "high", "max"]


def test_gpt_offers_its_own_levels():
    """reasonday-d4 reversed this: GPT, Gemini and Grok requests now carry the
    roster's saved level, so the roster offers each model's own levels
    (tests/test_reasonday_d4_levels.py covers every provider)."""
    from server.engine_rebuild.effort_system import roster_effort_options

    opts = roster_effort_options(get_model_config(GPT))
    assert opts["wired"] is True
    assert opts["levels"] and "none" not in opts["levels"]
    # negative: a model with no level knob still offers none
    assert roster_effort_options(get_model_config("deepseek-reasoner"))["levels"] == []


def _params(model_id, level, parameters=None):
    from server.engine_rebuild.anthropic_stream import _build_request_params
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    from server.engine_rebuild.workload import WorkloadKind

    config = model_id if not isinstance(model_id, str) else get_model_config(model_id)
    ctx = TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=level,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="s5-defaults",
        api_key="test-key",
        cache_breakpoints=(),
    )
    return _build_request_params(ctx)


def _parse(monkeypatch, model, parameters, provider="anthropic"):
    import server.routes.stream_request_parser as parser_mod

    record = {"provider": provider, "model": model, "api_key": "sk-test"}
    if parameters is not None:
        record["parameters"] = parameters
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m: False)
    config, _key, err = parser_mod.parse_stream_request({"message": "hi"})
    assert err is None, err
    return config


def test_opus_55_with_nothing_saved_runs_at_its_documented_default(monkeypatch):
    assert _parse(monkeypatch, OPUS_55, None).effort_level is EffortLevel.MEDIUM
    assert _parse(monkeypatch, FABLE_51, {}).effort_level is EffortLevel.HIGH


def test_extra_high_reaches_the_wire_for_opus_55(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    config = _parse(monkeypatch, OPUS_55, {"reasoning_effort": "xhigh"})
    assert config.effort_level is EffortLevel.XHIGH
    assert _params(OPUS_55, config.effort_level)["output_config"] == {"effort": "xhigh"}


def test_negative_a_level_the_model_does_not_list_falls_back_to_its_default(monkeypatch):
    """A saved xhigh on a model that does not list it (a hand-edited file, a
    model swap) never reaches the provider: the model's own default does."""
    assert _parse(monkeypatch, SONNET_5, {"reasoning_effort": "xhigh"}).effort_level is EffortLevel.HIGH


def test_a_request_body_extra_high_is_gated_on_the_documented_list():
    """CQ N1 (attempt 3): an explicit request-body ``xhigh`` reaches only a
    model the vendor documents it for; anywhere else the model's own default
    runs (the roster's default for a depth-control model, no effort at all
    for the rest -- what a body ``xhigh`` gave before S5 added the level)."""
    from server.engine_rebuild.effort_system import resolve_request_effort

    assert resolve_request_effort("xhigh", None, get_model_config(OPUS_55)) is EffortLevel.XHIGH
    assert resolve_request_effort("XHIGH ", None, get_model_config(OPUS_55)) is EffortLevel.XHIGH
    # negatives: not documented -> the model's default, never xhigh
    assert resolve_request_effort("xhigh", None, get_model_config(SONNET_5)) is EffortLevel.HIGH
    assert resolve_request_effort("xhigh", None, get_model_config("claude-sonnet-4-5")) is None
    assert resolve_request_effort("xhigh", None, get_model_config("gemini-2.5-pro")) is None
    # the gate touches xhigh only: other body levels pass as before
    assert resolve_request_effort("max", None, get_model_config(SONNET_5)) is EffortLevel.MAX
    assert resolve_request_effort("high", None, get_model_config("claude-sonnet-4-5")) is EffortLevel.HIGH


def test_agent_manager_keeps_a_saved_extra_high(tmp_path):
    from server.agent_manager import AgentManager

    mgr = AgentManager(str(tmp_path))
    kept = mgr._validate_parameters({"reasoning_effort": "xhigh"}, "anthropic", OPUS_55)
    assert kept["reasoning_effort"] == "xhigh"
    # negative: nonsense is still refused
    assert mgr._validate_parameters({"reasoning_effort": "ultra"}, "anthropic", OPUS_55)["reasoning_effort"] != "ultra"


# ===================================================================
# Longest reply: reaches the request the bridge builds
# ===================================================================

def test_longest_reply_rule():
    from server.engine_rebuild.roster_defaults import longest_reply_tokens

    assert longest_reply_tokens({"max_tokens_mode": "custom", "max_tokens": 4000}, 128000) == 4000
    assert longest_reply_tokens({"max_tokens_mode": "custom", "max_tokens": "4000"}, 128000) == 4000
    # clamped to the model's own limit
    assert longest_reply_tokens({"max_tokens_mode": "custom", "max_tokens": 999999}, 128000) == 128000
    # negatives: automatic, max, a legacy saved number with no mode, junk
    assert longest_reply_tokens({"max_tokens_mode": "auto", "max_tokens": 4000}, 128000) is None
    assert longest_reply_tokens({"max_tokens_mode": "max", "max_tokens": 4000}, 128000) is None
    assert longest_reply_tokens({"max_tokens": 4000}, 128000) is None
    assert longest_reply_tokens({"max_tokens_mode": "custom", "max_tokens": "abc"}, 128000) is None
    assert longest_reply_tokens({"max_tokens_mode": "custom", "max_tokens": 0}, 128000) is None
    assert longest_reply_tokens(None, 128000) is None


def test_a_custom_longest_reply_has_a_floor_of_256_tokens():
    """Attempt 3: OpenAI's Responses API refuses a tiny output cap, so the
    server clamps a Custom number up to 256 (the box says the same)."""
    from server.engine_rebuild.roster_defaults import LONGEST_REPLY_FLOOR, longest_reply_tokens

    assert LONGEST_REPLY_FLOOR == 256
    custom = lambda n: {"max_tokens_mode": "custom", "max_tokens": n}  # noqa: E731
    assert longest_reply_tokens(custom(1), 128000) == 256
    assert longest_reply_tokens(custom(255), 128000) == 256
    assert longest_reply_tokens(custom(256), 128000) == 256
    assert longest_reply_tokens(custom(257), 128000) == 257  # negative: above the floor is untouched
    # never above what the model can write, even when that is under the floor
    assert longest_reply_tokens(custom(1), 100) == 100


def test_a_tiny_custom_longest_reply_reaches_the_openai_body_as_the_floor(monkeypatch):
    from server.engine_rebuild.openai_stream import _build_payload
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    from server.engine_rebuild.workload import WorkloadKind

    config = _parse(monkeypatch, GPT, {"max_tokens_mode": "custom", "max_tokens": 1}, provider="openai")
    ctx = TurnContext(
        messages=({"role": "user", "content": "hello"},), system_blocks=("system",),
        enabled_tools=(), model_config=config.model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED), effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE, session_id="s5", api_key="k", cache_breakpoints=(),
    )
    body = _build_payload(ctx)
    assert body.get("max_completion_tokens", body.get("max_tokens")) == 256


def test_a_custom_longest_reply_is_the_anthropic_max_tokens(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    config = _parse(monkeypatch, OPUS_55, {"max_tokens_mode": "custom", "max_tokens": 4000})
    params = _params(config.model_config, config.effort_level)
    assert params["max_tokens"] == 4000


@pytest.mark.parametrize("saved", [
    None,
    {"max_tokens_mode": "auto"},
    {"max_tokens_mode": "max", "max_tokens": 4000},
    {"max_tokens": 4000},  # saved by the old knob, before Longest reply existed
])
def test_negative_anything_but_custom_leaves_the_model_limit(monkeypatch, saved):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    config = _parse(monkeypatch, OPUS_55, saved)
    params = _params(config.model_config, config.effort_level)
    assert params["max_tokens"] == get_model_config(OPUS_55).max_output_tokens


def test_a_custom_longest_reply_reaches_the_openai_body(monkeypatch):
    from server.engine_rebuild.openai_stream import _build_payload
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    from server.engine_rebuild.workload import WorkloadKind

    config = _parse(monkeypatch, GPT, {"max_tokens_mode": "custom", "max_tokens": 2000}, provider="openai")
    ctx = TurnContext(
        messages=({"role": "user", "content": "hello"},), system_blocks=("system",),
        enabled_tools=(), model_config=config.model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED), effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE, session_id="s5", api_key="k", cache_breakpoints=(),
    )
    body = _build_payload(ctx)
    assert body.get("max_completion_tokens", body.get("max_tokens")) == 2000


def test_the_saved_mode_survives_the_server_whitelist(tmp_path):
    from server.agent_manager import AgentManager

    mgr = AgentManager(str(tmp_path))
    kept = mgr._validate_parameters({"max_tokens_mode": "custom", "max_tokens": 4000}, "anthropic", OPUS_55)
    assert kept["max_tokens_mode"] == "custom" and kept["max_tokens"] == 4000
    dropped = mgr._validate_parameters({"max_tokens_mode": "bogus"}, "anthropic", OPUS_55)
    assert "max_tokens_mode" not in dropped


# ===================================================================
# The route the panel reads
# ===================================================================

class _Sent:
    status = None
    body = None


def _wire(monkeypatch):
    import server.routes.engine_rebuild_agent_capabilities as route

    sent = _Sent()

    def send(handler, payload, status=200):
        sent.status, sent.body = status, payload

    monkeypatch.setattr(route, "send_json_response", send)
    return route, sent


def test_roster_defaults_route_describes_effort_and_longest_reply(monkeypatch):
    route, sent = _wire(monkeypatch)
    q = {"provider": ["anthropic"], "model": [OPUS_55]}
    assert route.handle_get(object(), route._PREFIX + "roster-defaults", q) is True
    assert sent.status == 200
    body = sent.body
    assert body["display_name"] == "Claude Opus 5.5"
    assert body["effort"] == {"wired": True, "levels": ["low", "medium", "high", "xhigh", "max"], "default": "medium"}
    assert body["longest_reply"] == {"wired": True, "model_max": 128000, "floor": 256,
                                     "model_max_known": True, "unknown_cap": None}
    json.dumps(body)  # serialisable as sent


def test_negative_roster_defaults_route_refuses_a_missing_model(monkeypatch):
    route, sent = _wire(monkeypatch)
    assert route.handle_get(object(), route._PREFIX + "roster-defaults", {"provider": ["anthropic"]}) is True
    assert sent.status == 400


# ===================================================================
# Browser: what the person sees and clicks
# ===================================================================

sync_api = pytest.importorskip("playwright.sync_api")
import lib_phone_shell_harness as harness  # noqa: E402

FAKE_ROSTER = os.path.join(HERE, "browser-helpers", "sf1c-fake-roster.js")
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    # The server inherits this: its capability caches and what a provider's
    # refusal teaches it (learned.py) go to a temp folder, never the real relay/.
    relay_before = os.environ.get("HYPERRELAY_RELAY_DIR")
    os.environ["HYPERRELAY_RELAY_DIR"] = str(tmp_path_factory.mktemp("roster-defaults-relay"))
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        if relay_before is None:
            os.environ.pop("HYPERRELAY_RELAY_DIR", None)
        else:
            os.environ["HYPERRELAY_RELAY_DIR"] = relay_before
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module")
def chromium():
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # no bundled Chromium on this machine
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


def _page(chromium, server, viewport, preset=None, extra=None):
    """Open Settings > Model & providers with the fake roster. *preset* maps
    agent id -> parameters placed on the fake before the list loads; *extra*
    is a list of more agents added to it."""
    page = chromium.new_page(viewport=viewport, has_touch=viewport["width"] <= 600)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.errors = errors
    page.goto(server.url)
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined",
                           timeout=90000)
    page.evaluate(open(FAKE_ROSTER, encoding="utf-8").read())
    if preset:
        page.evaluate("(function(p){window.__sf1cFake.agents.forEach(function(a){"
                      "if(p[a.id]) a.parameters = p[a.id];});})(%s)" % json.dumps(preset))
    if extra:
        page.evaluate("(function(x){x.forEach(function(a){window.__sf1cFake.agents.push(a);});})(%s)"
                      % json.dumps(extra))
    if viewport["width"] <= 600:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=45000)
        page.evaluate("window.PhoneShell.openSheet('settings');"
                      " window.SettingsPhoneSheet.showLevelB('model-providers')")
    else:
        page.evaluate("window.settingsModal.open({section: 'model-providers'})")
    page.wait_for_function("document.querySelectorAll('[data-roster-card]').length > 2", timeout=20000)
    time.sleep(0.5)
    return page


def _click(page, selector):
    loc = page.locator(selector).first
    loc.scroll_into_view_if_needed()
    box = loc.bounding_box()
    assert box is not None, selector + " is not on screen"
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def _dlg(agent_id):
    return '[data-card-edit-view="%s"]' % agent_id


def _open_model(page, agent_id):
    _click(page, '[data-roster-card="%s"] [data-card-open]' % agent_id)
    page.wait_for_function("(function(s){return document.querySelector(s) !== null;})(%s)"
                           % json.dumps(_dlg(agent_id) + ' [data-knobs-loaded="1"]'), timeout=20000)
    time.sleep(0.2)
    return _dlg(agent_id)


def _last_update(page, agent_id):
    return page.evaluate(
        "(function(id){var l=window.__sf1cFake.log.filter(function(b){"
        "return b.action==='update' && b.agent_id===id;}); return l.length ? l[l.length-1] : null;})(%s)"
        % json.dumps(agent_id))


def _save(page, agent_id):
    before = len(page.evaluate("window.__sf1cFake.log"))
    _click(page, _dlg(agent_id) + " [data-edit-save]")
    page.wait_for_function("window.__sf1cFake.log.length > %d" % before, timeout=10000)
    return _last_update(page, agent_id)


def _text(page, selector):
    return page.evaluate("(function(s){var n=document.querySelector(s); return n ? n.textContent.trim() : null;})(%s)"
                         % json.dumps(selector))


def _efforts(page, dlg):
    return page.evaluate(
        "(function(s){return Array.from(document.querySelectorAll(s)).map(function(b){"
        "return {level:b.getAttribute('data-effort-level'), label:b.textContent.trim(),"
        " checked:b.getAttribute('aria-checked')==='true', def:b.hasAttribute('data-effort-default')};});})(%s)"
        % json.dumps(dlg + " [data-effort-level]"))


def test_the_panel_is_titled_defaults_for_the_model_with_one_plain_line(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-opus")
        assert _text(page, dlg + " [data-defaults-title]") == "Defaults for Claude Opus"
        line = _text(page, dlg + " [data-defaults-line]")
        assert "new chats" in line.lower() and "chat box" in line.lower()
        # the old heading is gone; the chat's own live controls are not copied here
        assert "Model settings" not in page.evaluate("document.querySelector('%s').innerText" % dlg)
        assert page.locator(dlg + " select#model-select, " + dlg + " [data-chat-effort]").count() == 0
        assert page.errors == []
    finally:
        page.close()


def test_effort_default_is_marked_for_opus_55_and_five_levels_are_offered(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-opus")
        efforts = _efforts(page, dlg)
        assert [e["label"] for e in efforts] == ["Low", "Medium", "High", "Extra high", "Max"]
        assert [e["level"] for e in efforts if e["def"]] == ["medium"]
        assert [e["level"] for e in efforts if e["checked"]] == ["medium"]  # nothing saved
        assert page.locator(dlg + " [data-effort-seg][role=radiogroup]").count() == 1
        assert "Default for Claude Opus 5.5" in _text(page, dlg + ' [data-knob="thinking"]')
        assert _text(page, dlg + " [data-effort-meaning]")
        # no cost chip without a citation; the plain reason instead
        assert page.locator(dlg + " [data-effort-cost]").count() == 0
        assert _text(page, dlg + " [data-effort-price]") == \
            "No price difference is shown: the provider does not publish one."
    finally:
        page.close()


def test_effort_default_is_high_for_a_model_that_documents_high(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-sonnet")
        efforts = _efforts(page, dlg)
        assert [e["level"] for e in efforts if e["def"]] == ["high"]
        assert "xhigh" not in [e["level"] for e in efforts]
    finally:
        page.close()


def test_clicking_extra_high_then_save_writes_it(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-opus")
        meaning_before = _text(page, dlg + " [data-effort-meaning]")
        _click(page, dlg + ' [data-effort-level="xhigh"]')
        assert [e["level"] for e in _efforts(page, dlg) if e["checked"]] == ["xhigh"]
        assert _text(page, dlg + " [data-effort-meaning]") != meaning_before
        sent = _save(page, "claude-opus")
        assert sent["agent"]["parameters"]["reasoning_effort"] == "xhigh"
        assert page.errors == []
    finally:
        page.close()


def test_negative_an_untouched_save_writes_no_effort_and_no_reply_mode(chromium, server):
    """Leaving the default alone keeps following the model's default: nothing
    is pinned on save, so a later vendor default change still applies."""
    page = _page(chromium, server, DESKTOP)
    try:
        _open_model(page, "claude-opus")
        params = _save(page, "claude-opus")["agent"]["parameters"]
        assert "reasoning_effort" not in params
        assert "max_tokens_mode" not in params
    finally:
        page.close()


def test_a_saved_effort_shows_checked_and_reset_returns_to_following_the_model(chromium, server):
    page = _page(chromium, server, DESKTOP, preset={"claude-opus": {"reasoning_effort": "low", "seed": 7}})
    try:
        dlg = _open_model(page, "claude-opus")
        assert [e["level"] for e in _efforts(page, dlg) if e["checked"]] == ["low"]
        _click(page, dlg + ' [data-knob="thinking"] [data-knob-reset]')
        assert [e["level"] for e in _efforts(page, dlg) if e["checked"]] == ["medium"]
        params = _save(page, "claude-opus")["agent"]["parameters"]
        assert "reasoning_effort" not in params
        assert params.get("seed") == 7, "a knob this panel did not touch must keep its saved value"
    finally:
        page.close()


def test_longest_reply_offers_automatic_max_and_a_number(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-opus")
        row = dlg + ' [data-knob="max_tokens"]'
        modes = page.evaluate(
            "Array.from(document.querySelectorAll('%s [data-reply-mode]')).map(function(b){"
            "return [b.getAttribute('data-reply-mode'), b.textContent.trim(), b.getAttribute('aria-checked')];})" % row)
        assert modes == [["auto", "Automatic", "true"], ["max", "Max", "false"], ["custom", "Custom", "false"]]
        assert "Longest reply" in _text(page, row)
        _click(page, row + ' [data-reply-mode="max"]')
        help_ = _text(page, row + " [data-reply-help]")
        assert "128,000 tokens" in help_ and "96,000 words" in help_
        assert not page.locator(row + " [data-reply-custom]").is_visible()
        _click(page, row + ' [data-reply-mode="custom"]')
        box = page.locator(row + " [data-reply-custom]")
        assert box.is_visible()
        box.fill("4000")
        assert "3,000 words" in _text(page, row + " [data-reply-help]")
        params = _save(page, "claude-opus")["agent"]["parameters"]
        assert params["max_tokens_mode"] == "custom" and params["max_tokens"] == 4000
    finally:
        page.close()


def test_rare_knobs_fold_under_more_options_and_say_coming_soon(chromium, server):
    page = _page(chromium, server, DESKTOP, preset={"claude-opus": {"system_prompt_override": "be terse"}})
    try:
        dlg = _open_model(page, "claude-opus")
        body = dlg + " [data-knob-more-body]"
        assert page.locator(dlg + " [data-knob-more]").count() == 1
        assert not page.locator(body).is_visible()
        # effort and Longest reply stay outside the fold
        assert page.locator(body + ' [data-knob="thinking"], ' + body + ' [data-knob="max_tokens"]').count() == 0
        _click(page, dlg + " [data-knob-more]")
        assert page.locator(body).is_visible()
        # aimakeup b2: the parked Custom instructions knob is retired -- its words are the
        # System prompt layer of the make-up panel -- and a pointer says where it went
        assert page.locator(body + ' [data-knob="system_prompt"]').count() == 0
        assert "Custom instructions are coming" not in _text(page, body)
        assert "Custom instructions moved" in _text(page, dlg + " [data-mkp-moved]")
        # an on/off setting is drawn as a switch: a track with a visible thumb
        thumb = page.locator(body + " .hr-roster-knob-switch").first.evaluate(
            "n => { var a = getComputedStyle(n, '::after');"
            " return {content: a.content, w: parseFloat(a.width) || 0}; }")
        assert thumb["content"] not in ("none", "normal") and thumb["w"] >= 14, thumb
        parked = body + ' [data-knob-parked="1"]'
        assert page.locator(parked + " textarea, " + parked + " input").first.is_disabled()
        # nothing the person saved is lost: the retired knob's words stay on the profile
        params = _save(page, "claude-opus")["agent"]["parameters"]
        # a parked knob keeps what was saved and never writes anything new
        assert params.get("system_prompt_override") == "be terse"
        assert "temperature" not in params and "top_p" not in params
    finally:
        page.close()


def test_negative_effort_says_no_setting_where_the_model_has_no_level(chromium, server):
    """reasonday-d4 reversed the GPT half: gpt-main now offers GPT's levels.
    Gemini 2.5 Flash thinks by a token budget and takes no level: plain words
    saying so, no Coming soon, no levels, nothing saved."""
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "gpt-main")
        assert page.locator(dlg + " [data-effort-level]").count() >= 3
        assert "chat box" in _text(page, dlg + " [data-defaults-line]").lower()
        assert "reasoning_effort" not in _save(page, "gpt-main")["agent"]["parameters"]
    finally:
        page.close()
    budget_model = {"id": "gem25", "name": "Gemini 2.5", "provider": "google",
                    "model": "gemini-2.5-flash", "api_key": "fake***0003", "enabled": True,
                    "parameters": {}}
    page = _page(chromium, server, DESKTOP, extra=[budget_model])
    try:
        dlg = _open_no_row(page, "gem25", False)  # past the first eight
        row = dlg + ' [data-knob="thinking"]'
        assert page.locator(row + ' [data-effort-none="budget"]').count() == 1
        assert "token budget" in _text(page, row)
        assert "Coming soon" not in _text(page, row)
        assert page.locator(dlg + " [data-effort-level]").count() == 0
        # the panel line does not point at a chat-box effort this model lacks
        line = _text(page, dlg + " [data-defaults-line]")
        assert "new chats" in line.lower() and "chat box" not in line.lower(), line
        saved = _save(page, "gem25")["agent"]["parameters"]
        assert "reasoning_effort" not in saved and "thinking_level" not in saved
    finally:
        page.close()


def test_reordering_keeps_every_other_saved_setting(chromium, server):
    """A drag once wiped a model's effort (the order rode on a per-model
    update that REPLACES parameters). rosterdrag: the order is one save of
    its own (/api/agents/reorder) and no model's settings are sent at all."""
    from test_composer_image_drop import _reorder_by_mouse  # the real-mouse drag

    page = _page(chromium, server, DESKTOP,
                 preset={"claude-sonnet": {"reasoning_effort": "low", "seed": 3}})
    try:
        before, after, _mid, _over = _reorder_by_mouse(page, "unused.png")
        assert after != before
        log = page.evaluate("window.__sf1cFake.log")
        assert [b["action"] for b in log] == ["reorder"], log
        assert _last_update(page, "claude-sonnet") is None
        kept = page.evaluate("window.__sf1cFake.agents.filter(function(a){"
                             "return a.id==='claude-sonnet';})[0].parameters")
        assert kept["reasoning_effort"] == "low" and kept["seed"] == 3, kept
    finally:
        page.close()


def test_model_rows_use_one_neutral_tile_and_a_mono_id(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        tiles = page.evaluate(
            "Array.from(document.querySelectorAll('[data-roster-card] .hr-roster-mark')).map(function(m){"
            "return getComputedStyle(m).backgroundColor;})")
        assert len(set(tiles)) == 1, "provider-coloured tiles: %r" % tiles
        meta = page.locator('[data-roster-card="claude-opus"] [data-card-model-id]')
        assert meta.get_attribute("title") == "claude-opus-5-5"
        assert "monospace" in meta.evaluate("n => getComputedStyle(n).fontFamily").lower() or \
            "mono" in meta.evaluate("n => getComputedStyle(n).fontFamily").lower()
        add = page.locator("[data-add-model]")
        assert add.inner_text().strip() == "Add a model"
        # the status words are the friendly pill, and the state stays machine-readable
        chip = page.locator('[data-roster-card="claude-opus"] [data-card-chip]')
        assert chip.get_attribute("data-state") == "ready"
        assert chip.locator(".hr-set-pill").count() == 1
    finally:
        page.close()


def test_phone_panel_segments_are_touch_sized_and_the_id_wraps(chromium, server):
    page = _page(chromium, server, PHONE)
    try:
        meta = page.locator('[data-roster-card="claude-opus"] [data-card-model-id]')
        assert meta.evaluate("n => getComputedStyle(n).whiteSpace") != "nowrap"
        assert meta.evaluate("n => n.scrollWidth <= n.clientWidth + 1"), "model id clipped on the phone"
        # the id sits on its own line under the provider, unbroken (no "claude-" / "opus-5-5")
        prov = page.locator('[data-roster-card="claude-opus"] .hr-roster-row-provider')
        assert meta.evaluate("n => n.getBoundingClientRect().top") >=             prov.evaluate("n => n.getBoundingClientRect().bottom") - 1, "id shares the provider line"
        assert meta.evaluate(
            "n => n.getBoundingClientRect().height < parseFloat(getComputedStyle(n).fontSize) * 2.2"),             "model id broken across lines on the phone"
        page.locator('[data-roster-card="claude-opus"] [data-card-open]').first.tap()
        dlg = _dlg("claude-opus")
        page.wait_for_function("(function(s){return document.querySelector(s) !== null;})(%s)"
                               % json.dumps(dlg + ' [data-knobs-loaded="1"]'), timeout=20000)
        heights = page.evaluate(
            "(function(s){return Array.from(document.querySelectorAll(s)).map(function(b){"
            "return b.getBoundingClientRect().height;});})(%s)" % json.dumps(dlg + " [data-effort-level]"))
        assert len(heights) == 5 and min(heights) >= 44, heights
        width = page.evaluate("document.querySelector(%s).getBoundingClientRect().right"
                              % json.dumps(dlg + " [data-effort-seg]"))
        assert width <= PHONE["width"], "effort control runs off the phone screen"
        assert page.errors == []
    finally:
        page.close()


# phoneparity-refresh (2026-09-25): the phone row carries a 44 px reorder grip
# as well as the tile, the name, the switch and the menu. These pin that the
# grip costs no one their model id: at every phone width nothing is clipped or
# runs off the row, every finger target stays 44 px, and the ids fit on one
# line wherever the width allows it. The longest id the Rebuild model table
# knows (grok-4-1-fast-reasoning) and a two-letter one ride along.

ROW_EXTRA = [
    {"id": "long-id", "name": "Grok fast", "provider": "xai", "model": "grok-4-1-fast-reasoning",
     "api_key": "fake***0005", "enabled": True, "parameters": {}},
    {"id": "short-id", "name": "O3", "provider": "openai", "model": "o3",
     "api_key": "fake***0002", "enabled": True, "parameters": {}},
]

_ROWS = """() => Array.from(document.querySelectorAll('[data-roster-card]'))
 .filter(r => r.getClientRects().length > 0).map(r => {
  const box = el => { const b = el.getBoundingClientRect(); return {l: b.left, r: b.right, w: b.width, h: b.height}; };
  const shown = el => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  const id = r.querySelector('[data-card-model-id]'), name = r.querySelector('.hr-roster-row-name');
  const row = box(r), grip = r.querySelector('.hr-roster-grip'), mark = r.querySelector('.hr-roster-mark');
  const targets = ['.hr-roster-switch', '.hr-roster-menu-btn'].map(s => box(r.querySelector(s)));
  return {card: r.getAttribute('data-roster-card'),
          overflow: r.scrollWidth > r.clientWidth + 1,
          idClipped: id.scrollWidth > id.clientWidth + 1,
          idLines: id.getBoundingClientRect().height / parseFloat(getComputedStyle(id).fontSize),
          nameCut: name.scrollWidth > name.clientWidth + 1,
          grip: box(grip), gripShown: shown(grip) && getComputedStyle(grip).opacity === '1',
          markShown: shown(mark),
          targets: targets, row: row};
 })"""


@pytest.mark.parametrize("width", [320, 390, 600])
def test_phone_rows_fit_with_the_grip_at_every_phone_width(chromium, server, width):
    page = _page(chromium, server, {"width": width, "height": 844}, extra=ROW_EXTRA)
    try:
        _click(page, "[data-roster-show-all]")
        rows = {r["card"]: r for r in page.evaluate(_ROWS)}
        assert len(rows) == 10, sorted(rows)
        for card, r in rows.items():
            assert not r["overflow"], "%s: the row runs off its own box at %d px" % (card, width)
            assert not r["idClipped"], "%s: the model id is clipped at %d px" % (card, width)
            assert r["gripShown"] and r["grip"]["w"] >= 44 and r["grip"]["h"] >= 44, (card, r["grip"])
            for t in r["targets"]:
                assert t["w"] >= 44 and t["h"] >= 44, (card, t)
                assert t["r"] <= r["row"]["r"] + 1, "%s: a control sits off the row at %d px" % (card, width)
            assert r["grip"]["r"] <= min(t["l"] for t in r["targets"]), "%s: the grip overlaps a control" % card
            assert r["markShown"] == (width >= 360), "%s: tile shown=%s at %d px" % (card, r["markShown"], width)
        # the ids: a short one is one line everywhere; a 15-letter one from 390
        # up; the longest known one from 600 up (below that it wraps, whole)
        assert rows["short-id"]["idLines"] < 2.2
        if width >= 390:
            assert rows["claude-opus"]["idLines"] < 2.2, rows["claude-opus"]
            assert rows["claude-sonnet"]["idLines"] < 2.2, rows["claude-sonnet"]
        if width >= 600:
            assert rows["long-id"]["idLines"] < 2.2, rows["long-id"]
        # the name is read, not guessed: "Claude Opus" is whole at every width
        assert not rows["claude-opus"]["nameCut"], "the model name is cut at %d px" % width
        assert page.errors == []
    finally:
        page.close()


def test_desktop_row_keeps_its_layout(chromium, server):
    """Polarity: the phone tightening never reaches the PC row -- the hidden
    14 px grip, the 36 px tile and the 12 px gaps stay as they were."""
    page = _page(chromium, server, DESKTOP)
    try:
        style = page.evaluate(
            "(function(){var r=document.querySelector('[data-roster-card=\"claude-opus\"]');"
            "var g=r.querySelector('.hr-roster-grip').getBoundingClientRect(), cs=getComputedStyle(r);"
            "return {cols: cs.gridTemplateColumns.split(' ').slice(0, 2), gap: cs.columnGap,"
            " areas: cs.gridTemplateAreas, grip: [g.width, g.height],"
            " mark: r.querySelector('.hr-roster-mark').getClientRects().length > 0};})()")
        assert style["cols"] == ["14px", "36px"], style
        assert style["gap"] == "12px", style
        assert style["areas"] == '"grip mark main chip moves switch menu"', style  # persona-b2s added the Move up/down column
        assert style["grip"] == [14, 28], style
        assert style["mark"] is True
    finally:
        page.close()


def test_a_long_list_shows_eight_then_show_all(chromium, server):
    extra = [{"id": "extra-%d" % i, "name": "Extra %d" % i, "provider": "openai", "model": "gpt-5.2",
              "api_key": "fake***0002", "enabled": True, "parameters": {}} for i in (1, 2)]
    page = _page(chromium, server, DESKTOP, extra=extra)
    try:
        def visible():
            return page.evaluate("Array.from(document.querySelectorAll('[data-roster-card]'))"
                                 ".filter(function(r){return r.getClientRects().length > 0;}).length")
        assert visible() == 8
        btn = page.locator("[data-roster-show-all]")
        assert btn.inner_text().strip() == "Show all 10 models"
        _click(page, "[data-roster-show-all]")
        assert visible() == 10
        assert page.locator("[data-roster-show-all]").count() == 0
    finally:
        page.close()


def test_negative_eight_or_fewer_models_have_no_show_all(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        assert page.locator("[data-roster-card]").count() == 8
        assert page.locator("[data-roster-show-all]").count() == 0
    finally:
        page.close()


def test_the_add_dialog_offers_the_chosen_models_defaults(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        _click(page, "[data-add-model]")
        page.wait_for_selector("[data-add-dialog] [data-add-provider]", timeout=5000)
        page.select_option("[data-add-provider]", "anthropic")
        page.wait_for_function("document.querySelector('[data-add-model-select] option[value=\"claude-opus-5-5\"]')"
                               " !== null", timeout=8000)
        page.select_option("[data-add-model-select]", "claude-opus-5-5")
        summary = page.locator("[data-add-dialog] .hr-roster-advanced-summary")
        assert summary.inner_text().strip() == "Defaults for this model"
        summary.click()
        page.wait_for_selector("[data-add-knobs] [data-effort-seg]", timeout=8000)
        levels = page.evaluate(
            "Array.from(document.querySelectorAll('[data-add-knobs] [data-effort-level]')).map(function(b){"
            "return [b.getAttribute('data-effort-level'), b.hasAttribute('data-effort-default')];})")
        assert [lv for lv, d in levels if d] == ["medium"]
        assert len(levels) == 5
        assert page.errors == []
    finally:
        page.close()


# ===================================================================
# Attempt 3 (Spec + CQ review): Reset is kept, the floor, parked switches
# ===================================================================

def _reply_modes_checked(page, row):
    return page.evaluate(
        "(function(s){return Array.from(document.querySelectorAll(s)).filter(function(b){"
        "return b.getAttribute('aria-checked')==='true';}).map(function(b){"
        "return b.getAttribute('data-reply-mode');});})(%s)" % json.dumps(row + " [data-reply-mode]"))


def test_longest_reply_reset_is_kept_through_save_and_reopen(chromium, server):
    """The blocker: Reset set 'not chosen', the reader then wrote nothing, and
    the save merged the old parameters back -- a saved Custom cap survived."""
    preset = {"claude-opus": {"max_tokens_mode": "custom", "max_tokens": 4000, "seed": 7}}
    page = _page(chromium, server, DESKTOP, preset=preset)
    try:
        dlg = _open_model(page, "claude-opus")
        row = dlg + ' [data-knob="max_tokens"]'
        assert _reply_modes_checked(page, row) == ["custom"]
        _click(page, row + " [data-knob-reset]")
        assert _reply_modes_checked(page, row) == ["auto"]
        params = _save(page, "claude-opus")["agent"]["parameters"]
        assert "max_tokens_mode" not in params and "max_tokens" not in params, params
        assert params.get("seed") == 7, "a knob this panel did not touch must keep its saved value"
        dlg = _open_model(page, "claude-opus")
        assert _reply_modes_checked(page, dlg + ' [data-knob="max_tokens"]') == ["auto"]
        assert page.errors == []
    finally:
        page.close()


def test_longest_reply_custom_has_a_256_token_floor_said_in_plain_words(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-opus")
        row = dlg + ' [data-knob="max_tokens"]'
        _click(page, row + ' [data-reply-mode="custom"]')
        box = page.locator(row + " [data-reply-custom]")
        assert box.get_attribute("min") == "256"
        box.fill("100")
        assert page.locator(row).get_attribute("data-invalid") == "1"
        help_ = _text(page, row + " [data-reply-help]")
        assert "256" in help_ and "128,000" in help_, help_
        before = len(page.evaluate("window.__sf1cFake.log"))
        _click(page, dlg + " [data-edit-save]")
        time.sleep(0.4)
        assert len(page.evaluate("window.__sf1cFake.log")) == before, "an under-floor number must not save"
        box.fill("256")
        assert page.locator(row).get_attribute("data-invalid") is None
        params = _save(page, "claude-opus")["agent"]["parameters"]
        assert params["max_tokens_mode"] == "custom" and params["max_tokens"] == 256
        assert page.errors == []
    finally:
        page.close()


def test_a_parked_switch_is_grey_and_says_its_saved_state_in_a_word(chromium, server):
    preset = {"claude-opus": {"tool_use": True, "streaming": False}}
    page = _page(chromium, server, DESKTOP, preset=preset)
    try:
        dlg = _open_model(page, "claude-opus")
        _click(page, dlg + " [data-knob-more]")
        on_row = dlg + ' [data-knob="tool_use"]'
        off_row = dlg + ' [data-knob="streaming"]'
        assert page.locator(on_row).get_attribute("data-knob-parked") == "1"
        bg = "n => getComputedStyle(n).backgroundColor"
        on_bg = page.locator(on_row + " .hr-roster-knob-switch").evaluate(bg)
        off_bg = page.locator(off_row + " .hr-roster-knob-switch").evaluate(bg)
        assert on_bg == off_bg, "a parked switch saved On must not show the violet On track: %s vs %s" % (on_bg, off_bg)
        assert _text(page, on_row + " [data-knob-state]") == "On"
        assert _text(page, off_row + " [data-knob-state]") == "Off"
        params = _save(page, "claude-opus")["agent"]["parameters"]
        assert params.get("tool_use") is True and params.get("streaming") is False
        assert page.errors == []
    finally:
        page.close()


# ===================================================================
# modelsense-floor attempt 3 (addendum 2 BLOCKING 2): a model with no row
# of its own has no known reply limit. Longest reply must not quote the safe
# floor's 4,096 placeholder, and Custom must allow more than 4,096 -- on the
# desktop layout AND the phone layout (the temporary loop rule).
# ===================================================================

_NO_ROW = [
    {"id": "mystery-gpt", "name": "Mystery GPT", "provider": "openai", "model": "gpt-9-mystery",
     "api_key": "fake***0002", "enabled": True, "parameters": {}},
    {"id": "mystery-claude", "name": "Mystery Claude", "provider": "anthropic",
     # newmodels N1: claude-opus-9 is now assumed from claude-opus-5-5; a new
     # name continues no line, so its limit is still unknown
     "model": "claude-newfamily-9", "api_key": "fake***0001", "enabled": True, "parameters": {}},
]


def _act(page, selector, phone):
    loc = page.locator(selector).first
    loc.scroll_into_view_if_needed()
    if phone:
        loc.tap()
    else:
        _click(page, selector)


def _open_no_row(page, agent_id, phone):
    if page.locator("[data-roster-show-all]").count():   # ten models: past the first eight
        _act(page, "[data-roster-show-all]", phone)
        time.sleep(0.2)
    _act(page, '[data-roster-card="%s"] [data-card-open]' % agent_id, phone)
    page.wait_for_function("(function(s){return document.querySelector(s) !== null;})(%s)"
                           % json.dumps(_dlg(agent_id) + ' [data-knobs-loaded="1"]'), timeout=20000)
    time.sleep(0.2)
    return _dlg(agent_id)


def _assert_on_screen(page, selector, viewport):
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"] + 1, (selector, box)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop-1280x800", "phone-390x844"])
def test_longest_reply_for_a_model_with_no_known_limit(chromium, server, viewport):
    phone = viewport["width"] <= 600
    page = _page(chromium, server, viewport, extra=_NO_ROW)
    try:
        dlg = _open_no_row(page, "mystery-gpt", phone)
        row = dlg + ' [data-knob="max_tokens"]'
        help_sel = row + " [data-reply-help]"
        # Automatic: no invented number, the provider's own default
        auto = _text(page, help_sel)
        assert "provider's own default" in auto and "4,096" not in auto, auto
        assert "no published reply limit" in auto, auto
        _assert_on_screen(page, help_sel, viewport)
        # Max: the same truth, still no number
        _act(page, row + ' [data-reply-mode="max"]', phone)
        mx = _text(page, help_sel)
        assert mx.startswith("Max:") and "provider's own default" in mx and "4,096" not in mx, mx
        assert _save(page, "mystery-gpt")["agent"]["parameters"]["max_tokens_mode"] == "max"
        # Custom above 4,096 is allowed and saved
        dlg = _open_no_row(page, "mystery-gpt", phone)
        row = dlg + ' [data-knob="max_tokens"]'
        _act(page, row + ' [data-reply-mode="custom"]', phone)
        box = page.locator(row + " [data-reply-custom]")
        assert box.is_visible()
        assert box.get_attribute("max") == "32768"
        box.fill("20000")
        assert page.locator(row).get_attribute("data-invalid") is None
        assert "20,000 tokens" in _text(page, row + " [data-reply-help]")
        _assert_on_screen(page, row + " [data-reply-custom]", viewport)
        params = _save(page, "mystery-gpt")["agent"]["parameters"]
        assert params["max_tokens_mode"] == "custom" and params["max_tokens"] == 20000, params
        # a provider that needs a number is told the number it really gets
        dlg = _open_no_row(page, "mystery-claude", phone)
        claude_help = _text(page, dlg + ' [data-knob="max_tokens"] [data-reply-help]')
        assert "32,768 tokens" in claude_help and "4,096" not in claude_help, claude_help
        assert page.errors == []
    finally:
        page.close()


def test_negative_a_model_with_a_known_limit_still_quotes_it(chromium, server):
    page = _page(chromium, server, DESKTOP)
    try:
        dlg = _open_model(page, "claude-opus")
        auto = _text(page, dlg + ' [data-knob="max_tokens"] [data-reply-help]')
        assert "128,000 tokens" in auto and "provider's own default" not in auto, auto
    finally:
        page.close()


# ===================================================================
# modelsense-floor attempt 4 (addendum 3 fixes 3 and 5), desktop AND phone.
# Fix 3: once the provider has named the model's limit, Longest reply says
# that number, never 32,768. The server's side is pinned in
# tests/test_modelsense.py (test_the_served_longest_reply_uses_a_learned_limit);
# here the REAL route answer is taken and only its longest_reply is swapped
# for the served learned shape (DISCLOSED: page.route over the real fetch).
# Fix 5: a failed defaults request never brings back "up to 4,096": the row
# says it could not be loaded, keeps the saved choice, and Try again loads it.
# ===================================================================

_DEFAULTS_ROUTE = "**/agent-capabilities/roster-defaults*"


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop-1280x800", "phone-390x844"])
def test_longest_reply_uses_a_limit_the_provider_named(chromium, server, viewport):
    phone = viewport["width"] <= 600
    page = _page(chromium, server, viewport, extra=_NO_ROW)
    try:
        def learned(route):
            if "claude-newfamily-9" not in route.request.url:
                return route.continue_()
            body = route.fetch().json()
            body["longest_reply"].update(model_max=16000, model_max_known=True,
                                         unknown_cap=None, learned_limit=16000)
            route.fulfill(json=body)
        page.route(_DEFAULTS_ROUTE, learned)
        dlg = _open_no_row(page, "mystery-claude", phone)
        row = dlg + ' [data-knob="max_tokens"]'
        help_sel = row + " [data-reply-help]"
        auto = _text(page, help_sel)
        assert "16,000 tokens" in auto and "32,768" not in auto and "4,096" not in auto, auto
        _act(page, row + ' [data-reply-mode="max"]', phone)
        mx = _text(page, help_sel)
        assert mx.startswith("Max:") and "16,000 tokens" in mx and "32,768" not in mx, mx
        _act(page, row + ' [data-reply-mode="custom"]', phone)
        box = page.locator(row + " [data-reply-custom]")
        assert box.get_attribute("max") == "16000"
        box.fill("20000")                                   # above the named limit
        assert page.locator(row).get_attribute("data-invalid") == "1"
        assert "16,000" in _text(page, help_sel)
        box.fill("12000")
        assert page.locator(row).get_attribute("data-invalid") is None
        _assert_on_screen(page, help_sel, viewport)
        params = _save(page, "mystery-claude")["agent"]["parameters"]
        assert params["max_tokens_mode"] == "custom" and params["max_tokens"] == 12000, params
        assert page.errors == []
    finally:
        page.close()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop-1280x800", "phone-390x844"])
def test_a_failed_defaults_request_never_guesses_a_limit(chromium, server, viewport):
    phone = viewport["width"] <= 600
    extra = [dict(a, parameters={"max_tokens_mode": "custom", "max_tokens": 9000})
             if a["id"] == "mystery-claude" else a for a in _NO_ROW]
    page = _page(chromium, server, viewport, extra=extra)
    try:
        page.route(_DEFAULTS_ROUTE, lambda route: route.abort())
        dlg = _open_no_row(page, "mystery-claude", phone)
        row = dlg + ' [data-knob="max_tokens"]'
        line = _text(page, row + " [data-reply-unloaded]")
        assert line and "could not be loaded" in line and "saved choice is kept" in line, line
        whole = _text(page, row)
        for wrong in ("4,096", "32,768", "8,192", "Automatic:"):
            assert wrong not in whole, (wrong, whole)
        _assert_on_screen(page, row + " [data-reply-retry]", viewport)
        # saving now keeps the saved Custom number untouched
        params = _save(page, "mystery-claude")["agent"]["parameters"]
        assert params.get("max_tokens_mode") == "custom" and params.get("max_tokens") == 9000, params
        # Try again, with the route answering: the row is painted for real
        dlg = _open_no_row(page, "mystery-claude", phone)
        row = dlg + ' [data-knob="max_tokens"]'
        page.unroute(_DEFAULTS_ROUTE)
        _act(page, row + " [data-reply-retry]", phone)
        page.wait_for_function("(function(s){return document.querySelector(s) !== null;})(%s)"
                               % json.dumps(row + " [data-reply-help]"), timeout=10000)
        assert page.locator(row + " [data-reply-unloaded]").count() == 0
        custom = _text(page, row + " [data-reply-help]")
        assert "9,000 tokens" in custom, custom
        assert page.errors == []
    finally:
        page.close()
