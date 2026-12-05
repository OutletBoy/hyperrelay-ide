"""A2 hotfix (2026-05-29, §4.7.5): saveEditAgent must capture the agent id BEFORE
hideEditAgentView() nulls editingAgent, so the post-save hyperrelay:roster-updated
dispatch does not dereference null.

Root cause (systematic-debugging trace): the Sprint 12.7 S1 settings->hub bridge added a
roster-updated dispatch that reads `editingAgent.id`, but it runs AFTER hideEditAgentView()
sets `editingAgent = null` (+ two awaits) -> "can't access property 'id', editingAgent is
null". The PATCH itself succeeds (the fetch body read the id before the null); only the
post-save event crashed. Pre-existing latent bug, exposed by cap-parity's working Gemini
level select prompting users to save edited Gemini agents.

Fix: capture `const savedAgentId = editingAgent.id` right after the non-null guard; use it at
both the PATCH body and the roster-updated dispatch. This tripwire bans the regression.

Asserts on the SPECIFIC code forms (`agent_id:`/`agentId:` bindings), NOT bare substrings, so
the explanatory comment in saveEditAgent (which mentions editingAgent.id as prose) is not matched.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EDIT_JS = REPO / "js" / "components" / "settings-tabs" / "agent-edit.js"


def test_save_captures_agent_id_before_hide():
    src = EDIT_JS.read_text(encoding="utf-8")
    idx = src.find("async function saveEditAgent")
    assert idx != -1, "saveEditAgent must exist."
    save = src[idx:]

    # the fix captures a local id right after the non-null guard
    assert "const savedAgentId = editingAgent.id" in save, (
        "saveEditAgent MUST capture savedAgentId before hideEditAgentView() nulls editingAgent.")

    # the PATCH body + the post-save roster-updated dispatch MUST use the captured local,
    # NOT editingAgent.id (which is null after hideEditAgentView()).
    assert "agent_id: savedAgentId" in save, "the PATCH body MUST send agent_id: savedAgentId."
    assert "agentId: savedAgentId" in save, "the roster-updated dispatch MUST use agentId: savedAgentId."

    # REGRESSION BAN: neither binding may read editingAgent.id (the null-deref the hotfix closes).
    assert "agent_id: editingAgent.id" not in save, "the PATCH body MUST NOT read editingAgent.id."
    assert "agentId: editingAgent.id" not in save, (
        "the roster-updated dispatch MUST NOT read editingAgent.id (null after hideEditAgentView).")
