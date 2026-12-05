"""PF-2 phonelayout-model -- the Model sheet body writes desktop state.

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf2-phonelayout-model-the-model-sheet-body.md

Done-tests: changing a control in the sheet is what the next mocked stream
request carries, both directions, for model / effort / thinking / temperature
/ role. (persona b2: the Role row left the Model part for the sheet's Persona part;
its both-ways test moved to tests/test_persona_b2_panel.py::test_pb2_phone_role_both_ways.)
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
TAP_MIN = 44

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


# ---------------------------------------------------------------------------
# fixtures -- same live server + CDP shape as tests/test_ide_phone_sheets.py
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def server():
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _load(browser, server):
    last_err = None
    for _attempt in range(3):
        try:
            browser.set_viewport(PHONE[0], PHONE[1], mobile=True)
            browser.navigate(server.url)
            browser.wait_for("window.PhoneShell !== undefined", timeout=45)
            browser.wait_for("typeof window.setChatActiveModel === 'function'", timeout=45)
            browser.wait_for("document.getElementById('hr-bar-model') !== null", timeout=45)
            # Wait for startup GET /api/chat-model-choice to settle before
            # seeding local overrides so applyServerChoices cannot wipe them.
            browser.eval(
                "(async function(){ if (window.ChatModelChoice && "
                "typeof window.ChatModelChoice.loadChat === 'function') { "
                "await window.ChatModelChoice.loadChat(window.currentChat || 'default.json'); } })()"
            )
            browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
            browser.eval("window.PhoneShell.show('chat')")
            return browser
        except Exception as err:
            last_err = err
    raise last_err


@pytest.fixture
def phone(browser, server):
    _load(browser, server)
    return browser


# ---------------------------------------------------------------------------
# page helpers
# ---------------------------------------------------------------------------

_SEED = r"""
(function () {
  window.__hrStreamBodies = [];
  window.__hrManageBodies = [];
  window.__hrChoices = {};
  window.__hrCap = window.__hrCap || {
    supports_reasoning_effort: true,
    supports_thinking_config: true,
    thinking_levels: ["low", "medium", "high"],
    thinking_level_default: "high",
    temperature_max: 2.0,
    provider: "anthropic",
    is_max_effort_capable: true
  };
  window.__hrAgents = [
    {
      id: "agent-a", name: "Alpha", provider: "anthropic", model: "model-a",
      role_id: "default", enabled: true,
      parameters: { reasoning_effort: "medium", thinking_level: "high", temperature: 1.0 }
    },
    {
      id: "agent-b", name: "Beta", provider: "openai", model: "model-b",
      role_id: "default", enabled: true,
      parameters: { reasoning_effort: "medium", thinking_level: "high", temperature: 1.0 }
    }
  ];
  window.__hrRoles = [
    { id: "default", name: "Default" },
    { id: "architect", name: "Architect" }
  ];
  window._cachedAgents = window.__hrAgents;
  window.activeAgentId = "agent-a";
  window.currentChat = "default.json";
  if (typeof window.setChatActiveModel === "function") {
    window.setChatActiveModel("default.json", "agent-a", "", { localOnly: true });
    window.setChatActiveModel("default.json", "agent-b", "", { localOnly: true });
  }
  var sel = document.getElementById("target-selector");
  if (sel) {
    sel.innerHTML = "";
    window.__hrAgents.forEach(function (a) {
      var o = document.createElement("option");
      o.value = a.id;
      o.textContent = a.name;
      sel.appendChild(o);
    });
    sel.value = "agent-a";
  }
  var orig = window.fetch.bind(window);
  window.fetch = function (url, opts) {
    var u = (typeof url === "string") ? url : ((url && url.url) || String(url));
    var method = (opts && opts.method) || "GET";
    var parsed = null;
    try { if (opts && opts.body) parsed = JSON.parse(opts.body); } catch (e) { parsed = null; }
    if (u.indexOf("/api/engine-rebuild/chat") !== -1 || u.indexOf("/api/agent/v1/chat") !== -1) {
      window.__hrStreamBodies.push(parsed);
      return Promise.resolve(new Response("", { status: 200, headers: { "Content-Type": "text/event-stream" } }));
    }
    if (u.indexOf("/api/agents/manage") !== -1) {
      window.__hrManageBodies.push(parsed);
      var agent = null;
      for (var i = 0; i < window.__hrAgents.length; i++) {
        if (window.__hrAgents[i].id === (parsed && parsed.agent_id)) { agent = window.__hrAgents[i]; break; }
      }
      if (agent && parsed && parsed.action === "update" && parsed.agent && parsed.agent.parameters) {
        agent.parameters = Object.assign({}, agent.parameters, parsed.agent.parameters);
      }
      if (agent && parsed && parsed.action === "update_role") {
        agent.role_id = parsed.role_id;
      }
      window._cachedAgents = window.__hrAgents;
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    if (u.indexOf("/api/agents/active") !== -1) {
      if (parsed && parsed.agent_id) { window.activeAgentId = parsed.agent_id; }
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    if (u.indexOf("/api/agents/refresh-capabilities") !== -1) {
      var models = [
        { model_id: "model-a", display_name: "Model A" },
        { model_id: "model-b", display_name: "Model B" }
      ];
      return Promise.resolve(new Response(JSON.stringify({ models: models, absent_model_ids: [] }), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    if (method === "GET" && u.indexOf("/api/agents") !== -1) {
      return Promise.resolve(new Response(JSON.stringify({
        agents: window.__hrAgents, active_agent_id: window.activeAgentId
      }), { status: 200, headers: { "Content-Type": "application/json" } }));
    }
    if (u.indexOf("/api/engine-rebuild/agent-capabilities/") !== -1) {
      return Promise.resolve(new Response(JSON.stringify(window.__hrCap), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    if (u.indexOf("/api/roles") !== -1) {
      return Promise.resolve(new Response(JSON.stringify({ roles: window.__hrRoles }), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    if (u.indexOf("/api/ide/state") !== -1) {
      return Promise.resolve(new Response(JSON.stringify({ ok: true }), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    if (u.indexOf("/api/chat-model-choice") !== -1) {
      var chat = (parsed && parsed.chat) || window.currentChat || "default.json";
      if (!window.__hrChoices[chat]) { window.__hrChoices[chat] = {}; }
      if (method === "POST" && parsed && parsed.agent_id) {
        var cur = Object.assign({}, window.__hrChoices[chat][parsed.agent_id] || {});
        if ("model" in parsed) {
          if (parsed.model) { cur.model = parsed.model; } else { delete cur.model; }
        }
        if ("effort" in parsed) {
          if (parsed.effort) { cur.effort = parsed.effort; } else { delete cur.effort; }
        }
        if (Object.keys(cur).length > 0) { window.__hrChoices[chat][parsed.agent_id] = cur; }
        else { delete window.__hrChoices[chat][parsed.agent_id]; }
      }
      return Promise.resolve(new Response(JSON.stringify({ ok: true, choices: window.__hrChoices[chat] }), {
        status: 200, headers: { "Content-Type": "application/json" }
      }));
    }
    return orig(url, opts);
  };
  return true;
})()
"""


def _seed(browser):
    assert browser.eval(_SEED) is True


def _open_model(browser):
    browser.eval("document.getElementById('hr-bar-model').click()")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'model'", timeout=10)
    browser.wait_for(
        "document.querySelectorAll('#hr-sheet-body [data-hr-model]').length > 0",
        timeout=15,
    )


def _rect(browser, selector):
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()"
        % json.dumps(selector)
    )
    return json.loads(raw) if raw else None


def _click(browser, selector):
    browser.eval(
        "(function(){var n=document.querySelector(%s); if(!n) throw new Error('missing '+%s); n.click();})()"
        % (json.dumps(selector), json.dumps(selector))
    )


def _fire_stream(browser):
    return browser.eval(
        """
        (async function () {
          var agentId = window.activeAgentId;
          var agent = null;
          var list = window._cachedAgents || [];
          for (var i = 0; i < list.length; i++) {
            if (list[i].id === agentId) { agent = list[i]; break; }
          }
          var params = (agent && agent.parameters) || {};
          var mod = await import("/js/services/rebuild_stream_client.js");
          await mod.rebuildStreamClient.sendMessage("probe", [], {
            chat: window.currentChat || "default.json",
            agent_id: agentId,
            reasoning_effort: params.reasoning_effort,
            thinking_level: params.thinking_level,
            temperature: params.temperature,
            role_id: agent ? agent.role_id : undefined
          });
          return window.__hrStreamBodies[window.__hrStreamBodies.length - 1];
        })()
        """
    )


def _ready(phone, browser):
    _seed(browser)
    _open_model(browser)


# ---------------------------------------------------------------------------
# Done-tests -- both-direction mocked stream, one test per control
# ---------------------------------------------------------------------------

def test_picking_model_a_then_b_makes_the_second_stream_carry_b(phone, browser):
    _ready(phone, browser)
    assert browser.eval("document.querySelector('[data-hr-provider=\"anthropic\"]')") is not None
    assert browser.eval("document.querySelector('[data-hr-provider=\"openai\"]')") is not None
    a = _rect(browser, '[data-hr-model="model-a"]')
    b = _rect(browser, '[data-hr-model="model-b"]')
    assert a is not None and b is not None
    assert a["height"] >= TAP_MIN - 1, "model-a tap target is %s px" % a["height"]
    assert b["height"] >= TAP_MIN - 1, "model-b tap target is %s px" % b["height"]

    _click(browser, '[data-hr-model="model-a"]')
    first = _fire_stream(browser)
    assert first and first.get("model") == "model-a", first

    _click(browser, '[data-hr-model="model-b"]')
    second = _fire_stream(browser)
    assert second and second.get("model") == "model-b", second
    assert second.get("model") != first.get("model")


def test_picking_effort_high_then_low_makes_the_second_stream_carry_low(phone, browser):
    _ready(phone, browser)
    _click(browser, '[data-hr-effort="high"]')
    first = _fire_stream(browser)
    assert first and first.get("reasoning_effort") == "high", first

    _click(browser, '[data-hr-effort="low"]')
    second = _fire_stream(browser)
    assert second and second.get("reasoning_effort") == "low", second
    assert second.get("reasoning_effort") != first.get("reasoning_effort")


def test_picking_thinking_low_then_medium_makes_the_second_stream_carry_medium(phone, browser):
    _ready(phone, browser)
    _click(browser, '[data-hr-thinking="low"]')
    first = _fire_stream(browser)
    assert first and first.get("thinking_level") == "low", first

    _click(browser, '[data-hr-thinking="medium"]')
    second = _fire_stream(browser)
    assert second and second.get("thinking_level") == "medium", second
    assert second.get("thinking_level") != first.get("thinking_level")


def test_setting_temperature_then_another_makes_the_second_stream_carry_the_new_value(phone, browser):
    _ready(phone, browser)
    browser.eval(
        """
        (function () {
          var n = document.getElementById("hr-model-temp");
          if (!n) throw new Error("missing #hr-model-temp");
          n.value = "0.3";
          n.dispatchEvent(new Event("change", { bubbles: true }));
        })()
        """
    )
    first = _fire_stream(browser)
    assert first and abs(float(first.get("temperature")) - 0.3) < 0.001, first

    browser.eval(
        """
        (function () {
          var n = document.getElementById("hr-model-temp");
          n.value = "1.7";
          n.dispatchEvent(new Event("change", { bubbles: true }));
        })()
        """
    )
    second = _fire_stream(browser)
    assert second and abs(float(second.get("temperature")) - 1.7) < 0.001, second
    assert second.get("temperature") != first.get("temperature")


def test_picking_role_architect_then_default_makes_the_second_stream_carry_default(phone, browser):
    """persona b2: the Role row left the Model sheet for the sheet's Persona part, where
    tests/test_persona_b2_panel.py::test_pb2_phone_role_both_ways picks it both ways and
    checks the next message carries it (this harness's mocked models have no persona)."""
    _ready(phone, browser)
    assert not browser.eval("!!document.querySelector('#hr-sheet-body [data-hr-role]')")
    assert browser.eval("!!document.querySelector('#hr-sheet-body [data-mkp-acc=\"who\"]')")


# ---------------------------------------------------------------------------
# Honest-gate negatives: each capability operand hides its own row
# ---------------------------------------------------------------------------

def test_effort_row_is_absent_when_the_capability_denies_it(phone, browser):
    _seed(browser)
    browser.eval("window.__hrCap.supports_reasoning_effort = false")
    _open_model(browser)
    assert browser.eval("document.querySelector('[data-hr-effort]')") is None
    assert browser.eval("document.querySelector('[data-hr-thinking]')") is not None


def test_thinking_row_is_absent_when_supports_thinking_config_is_false(phone, browser):
    _seed(browser)
    browser.eval("window.__hrCap.supports_thinking_config = false")
    _open_model(browser)
    assert browser.eval("document.querySelector('[data-hr-thinking]')") is None
    assert browser.eval("document.querySelector('[data-hr-effort]')") is not None


def test_thinking_row_is_absent_when_thinking_levels_is_not_an_array(phone, browser):
    _seed(browser)
    browser.eval("window.__hrCap.thinking_levels = null")
    _open_model(browser)
    assert browser.eval("document.querySelector('[data-hr-thinking]')") is None
    assert browser.eval("document.querySelector('[data-hr-effort]')") is not None


def test_thinking_row_is_absent_when_thinking_levels_is_empty(phone, browser):
    _seed(browser)
    browser.eval("window.__hrCap.thinking_levels = []")
    _open_model(browser)
    assert browser.eval("document.querySelector('[data-hr-thinking]')") is None
    assert browser.eval("document.querySelector('[data-hr-effort]')") is not None


def test_temperature_row_is_absent_when_temperature_max_is_null(phone, browser):
    _seed(browser)
    browser.eval("window.__hrCap.temperature_max = null")
    _open_model(browser)
    assert browser.eval("document.getElementById('hr-model-temp')") is None
    assert browser.eval("document.querySelector('[data-hr-effort]')") is not None


def test_picking_model_b_leaves_only_b_pressed(phone, browser):
    _ready(phone, browser)
    _click(browser, '[data-hr-model="model-a"]')
    _click(browser, '[data-hr-model="model-b"]')
    pressed = browser.eval(
        """
        (function () {
          var nodes = document.querySelectorAll('#hr-sheet-body [data-hr-model][aria-pressed="true"]');
          return Array.prototype.map.call(nodes, function (n) {
            return n.getAttribute('data-hr-model');
          });
        })()
        """
    )
    assert pressed == ["model-b"], pressed


def test_filling_the_model_sheet_leaves_host_siblings_in_place(phone, browser):
    """phone-model-sheet.js fills its OWN #hr-model-sheet and never wipes the host.

    Opening a sheet is the shell's business: since PF-1 (phone-shell.js
    fillSheet) the shell clears the previous sheet's content and puts the
    model sheet's LLM controls (#hr-sheet-llm) in the body first -- that is the
    host sibling now, and the picker's fill must leave it. A sibling the host
    adds while the sheet is open must survive a re-fill (a roster update)."""
    _seed(browser)
    _open_model(browser)
    assert browser.eval("document.querySelector('#hr-sheet-body > #hr-sheet-llm') !== null"), (
        "the picker's fill wiped the shell's LLM controls"
    )
    browser.eval(
        """
        (function () {
          var body = document.getElementById('hr-sheet-body');
          var sib = document.createElement('div');
          sib.id = 'hr-composer-strip-probe';
          sib.textContent = 'keep';
          body.appendChild(sib);
          document.querySelectorAll('#hr-sheet-body [data-hr-model]').forEach(function (n) {
            n.setAttribute('data-stale', '1');
          });
          window.PhoneModelSheet.fill();
        })()
        """
    )
    browser.wait_for(
        "document.querySelectorAll('#hr-sheet-body [data-hr-model]').length > 0"
        " && !document.querySelector('#hr-sheet-body [data-stale]')",
        timeout=15,
    )
    assert browser.eval("document.getElementById('hr-composer-strip-probe') !== null")
    assert browser.eval("document.querySelector('#hr-sheet-body > #hr-sheet-llm') !== null")
    assert browser.eval("document.querySelectorAll('#hr-model-sheet').length") == 1


def test_summarizer_agent_is_not_a_model_choice(phone, browser):
    _seed(browser)
    browser.eval(
        """
        window.__hrAgents.push({
          id: "sum", name: "Summ", provider: "anthropic", model: "model-sum",
          role_id: "default", enabled: true, is_summarizer: true,
          parameters: { reasoning_effort: "medium", thinking_level: "high", temperature: 1.0 }
        });
        window._cachedAgents = window.__hrAgents;
        """
    )
    _open_model(browser)
    assert browser.eval("document.querySelector('[data-hr-model=\"model-sum\"]')") is None
    assert browser.eval("document.querySelector('[data-hr-model=\"model-a\"]')") is not None


def test_disabled_agent_is_not_a_model_choice(phone, browser):
    _seed(browser)
    browser.eval(
        """
        window.__hrAgents.push({
          id: "off", name: "Off", provider: "openai", model: "model-off",
          role_id: "default", enabled: false,
          parameters: { reasoning_effort: "medium", thinking_level: "high", temperature: 1.0 }
        });
        window._cachedAgents = window.__hrAgents;
        """
    )
    _open_model(browser)
    assert browser.eval("document.querySelector('[data-hr-model=\"model-off\"]')") is None
    assert browser.eval("document.querySelector('[data-hr-model=\"model-b\"]')") is not None
