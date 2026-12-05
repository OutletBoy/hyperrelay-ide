"""The S7 merge's drop check: S6 (Behaviour & Advanced as rows) and S7 (Chats,
Appearance, Sound, Shortcuts) both rewrote the settings registry and split
its helpers two different ways. The merged registry must hold EVERY setting
id, section and export of both sides, and both sides' descriptor fields, or a
setting silently stops rendering. The two id lists below are the census of
each branch tip taken before the merge was resolved (handback
docs/superpowers/handbacks/2026-09-24-settingslift-s7-mergefix-OPUS-2.md);
a later slice that removes a setting on purpose edits this list in the same
commit, and says so.

Run: py -m pytest tests/settings_redesign/test_registry_union.py -q
"""
import json
import os
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
REGISTRY = os.path.join(REPO, "js", "components", "settings", "settings-registry.js")

# settingslift-s6 at master 57938944e9e7: 82 static ids, in registry order.
S6_IDS = [
    "model-providers.roster", "model-providers.api-keys", "model-providers.web-search-delegate",
    "behaviour.overseer-enabled", "behaviour.overseer-reviewer", "behaviour.overseer-fallback",
    "behaviour.overseer-sensitivity", "behaviour.assist.web-fetch", "behaviour.assist.reach",
    "behaviour.assist.child-env", "behaviour.assist.shadow-snapshot", "behaviour.assist.audit-log",
    "behaviour.floor.secrets", "behaviour.floor.catastrophe", "behaviour.terminal-tool",
    "behaviour.tool-ceiling-enabled", "behaviour.tool-ceiling", "behaviour.tool-ceiling-override",
    "behaviour.skill-scan", "behaviour.skill-scan-provider", "behaviour.safety", "behaviour.security",
    "behaviour.rules-enabled", "behaviour.rules", "behaviour.workflows-enabled", "behaviour.workflows",
    "behaviour.roles", "chat-history.memories", "chat-history.learning", "chat-history.storage-cleanup",
    "compaction.auto", "compaction.trigger-percent", "compaction.trigger-token-cap", "compaction.model",
    "compaction.focus", "compaction.keep-last-n", "compaction.summary-card", "compaction.summary-length",
    "compaction.context-usage", "compaction.history", "chat-history.summarizer-enabled",
    "chat-history.summarizer", "speech.voice", "speech.speed", "speech.pitch", "speech.volume",
    "speech.preview", "speech.read-thinking", "speech.read-tools", "speech.copy-log",
    "appearance.audio-notifications", "appearance.keyboard-shortcuts", "loop.heartbeat-enabled",
    "loop.heartbeat-dispatch", "loop.heartbeat-interval", "loop.planner-context-mode",
    "loop.planner-active-hours", "loop.planner-weekdays", "loop.planner-start", "loop.planner-end",
    "loop.planner-timezone", "loop.planner-override-mode", "loop.planner-donor",
    "loop.planner-proactivity", "loop.heartbeat-pins", "loop.heartbeat-runtime",
    "advanced.prompt-version", "advanced.timeouts", "advanced.preset-pinpals", "advanced.preset-skills",
    "advanced.cost", "integrations.tailscale", "advanced.skills", "advanced.mcp", "advanced.rag",
    "advanced.rag-enabled", "advanced.rag-api-key", "integrations.plugins", "advanced.profile-library",
    "advanced.project-identity", "advanced.soul", "advanced.dreams",
]
# settingslift-s7 at 2f4eca508: all 82 of S6's ids plus these ten = 92.
S7_ONLY_IDS = [
    "chat-history.location", "chat-history.export", "chat-history.import",
    "chat-history.auto-titles", "chat-history.auto-delete", "appearance.theme",
    "appearance.accent", "appearance.text-size", "appearance.density", "appearance.code-font",
]
# Rows added after the merge, each by its own plan. A row missing from here
# and from both sides above is still an "extra" the merge check catches.
LATER_IDS = [
    # localvoice (docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md)
    "speech.engine", "speech.pc-voice",
    # bypasswalls ced81d47f (docs/PLANS/ide-product/2026-11-18-bypasswalls-the-person-can-see-what-bypass-still-stops.md)
    "behaviour.bypass-walls",
    # toolsfirst S1 (docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md)
    "behaviour.parallel-reads",
    # persona b2 (docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md)
    "advanced.persona-places",
]
S6_SECTIONS = ["model-providers", "behaviour", "chat-history", "compaction", "speech", "appearance",
               "loop", "integrations", "agent-identity", "usage-cost", "advanced"]
S7_SECTIONS = ["model-providers", "behaviour", "chat-history", "compaction", "speech", "appearance",
               "sound", "shortcuts", "loop", "integrations", "agent-identity", "usage-cost", "advanced"]
# Identical on both tips.
EXPORTS = ["COMING_LATER_COPY", "COMING_LATER_GROUP", "COMING_WITH_COMPACTION", "GROUPS",
           "SEARCH_ALIASES", "SECTIONS", "SECTION_IDS", "SETTINGS_REGISTRY", "TAB_ALIASES",
           "buildSearchIndex", "deriveReviewSettings", "deriveTimeoutSettings", "findGroup",
           "getAllSettingIds", "getGroupsForSection", "getResettableSettings", "getSections",
           "getSetting", "getSettingsForSection"]

# Imports the registry in Node and prints what the checks read. The derived
# rows are fed one server row each, so their fields are read too.
PROBE = r"""
import { pathToFileURL } from 'url';
const reg = await import(pathToFileURL(process.argv[1]).href);
const timeoutRows = [{ key: 'question', label: 'Question', default_seconds: 300, tier: 1 },
                     { key: 'fetch', label: 'Fetch', default_seconds: 30, tier: 2 }];
const reviewGroups = [{ group_id: 'commands', label: 'Commands' }];
const pick = (s) => s && ({ id: s.id, section: s.section, group: s.group && s.group.id,
    label: s.label, kind: s.kind, control: s.control, comingSoon: !!s.comingSoon,
    more: !!s.more, inline: !!s.inline, bare: !!s.bare, ownSave: !!s.ownSave,
    cardOwnsSave: !!s.cardOwnsSave, noLimit: !!s.noLimit, foldHeading: s.foldHeading || null,
    rowAttrs: s.rowAttrs || null, defaultValue: s.defaultValue });
const byId = {};
reg.SETTINGS_REGISTRY.forEach((s) => { byId[s.id] = pick(s); });
console.log(JSON.stringify({
    exports: Object.keys(reg).sort(),
    ids: reg.SETTINGS_REGISTRY.map((s) => s.id),
    sections: reg.SECTIONS.map((s) => s.id),
    groupless: reg.SETTINGS_REGISTRY.filter((s) => !s.group).map((s) => s.id),
    byId: byId,
    allIds: reg.getAllSettingIds({ timeoutRows, reviewGroups }),
    timeouts: reg.deriveTimeoutSettings(timeoutRows).map(pick),
    reviews: reg.deriveReviewSettings(reviewGroups).map(pick),
}));
"""


@pytest.fixture(scope="module")
def merged():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not on PATH")
    out = subprocess.run([node, "--input-type=module", "-e", PROBE, REGISTRY],
                         capture_output=True, text=True, timeout=60, cwd=REPO)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_every_id_from_both_sides_is_in_the_merged_registry(merged):
    union = S6_IDS + [i for i in S7_ONLY_IDS if i not in S6_IDS]
    assert len(union) == 92
    missing = [i for i in union if i not in merged["ids"]]
    assert missing == [], "settings dropped by the merge: %s" % missing
    extra = [i for i in merged["ids"] if i not in union and i not in LATER_IDS]
    assert extra == [], "settings neither side had: %s" % extra
    assert len(merged["ids"]) == len(set(merged["ids"])), "an id is listed twice"


def test_the_union_check_sees_a_dropped_id(merged):
    """Negative control: the same comparison over a list missing one id is red."""
    short = [i for i in merged["ids"] if i != "behaviour.terminal-tool"]
    union = S6_IDS + S7_ONLY_IDS
    assert [i for i in union if i not in short] == ["behaviour.terminal-tool"]


def test_order_keeps_both_sides(merged):
    # S6's rows keep S6's relative order except where S7 moved a Chats row;
    # S7's own list is the superset, so the merged list follows it exactly.
    order = merged["ids"]
    for a, b in (("chat-history.location", "chat-history.export"),
                 ("chat-history.storage-cleanup", "chat-history.auto-delete"),
                 ("behaviour.overseer-fallback", "behaviour.overseer-sensitivity"),
                 ("advanced.prompt-version", "advanced.timeouts"),
                 ("appearance.code-font", "appearance.audio-notifications"),
                 ("appearance.keyboard-shortcuts", "loop.heartbeat-enabled")):
        assert order.index(a) < order.index(b), (a, b)


def test_sections_and_exports_are_the_union(merged):
    assert merged["sections"] == S7_SECTIONS
    assert set(S6_SECTIONS) <= set(merged["sections"])
    assert merged["exports"] == EXPORTS
    assert merged["groupless"] == [], "rows whose group is not in the catalog: %s" % merged["groupless"]


def test_derived_rows_keep_their_ids_and_s6_fields(merged):
    for want in ("advanced.timeout.question", "advanced.timeout.fetch", "behaviour.review.commands"):
        assert want in merged["allIds"], want
    q, f = merged["timeouts"]
    assert q["noLimit"] and q["defaultValue"] == 300 and not q["more"], q
    assert f["more"], "a tier-2 time limit sits under More options"
    r = merged["reviews"][0]
    assert r["foldHeading"] == "Reasons an action gets reviewed" and r["more"], r
    assert r["rowAttrs"] == {"data-security-class-row": "commands"}, r


def test_s6_review_fixes_survive(merged):
    rows = merged["byId"]
    for sid in ("behaviour.terminal-tool", "behaviour.workflows-enabled",
                "behaviour.tool-ceiling-override", "advanced.prompt-version"):
        assert rows[sid]["comingSoon"], "%s must stay parked (Coming soon)" % sid
    assert rows["behaviour.overseer-sensitivity"]["control"]["type"] == "segmented"
    assert rows["behaviour.roles"]["ownSave"]
    assert rows["behaviour.rules"]["cardOwnsSave"] and rows["behaviour.workflows"]["cardOwnsSave"]
    assert rows["behaviour.security"]["bare"] and rows["advanced.timeouts"]["bare"]
    assert rows["advanced.preset-pinpals"]["inline"] and rows["advanced.preset-skills"]["inline"]
    assert rows["behaviour.assist.web-fetch"]["foldHeading"] == "Always on, to keep you safe"
    assert rows["behaviour.overseer-enabled"]["label"] == "Double-check risky actions"


def test_s7_review_fixes_survive(merged):
    rows = merged["byId"]
    theme = [o["label"] for o in rows["appearance.theme"]["control"]["options"]]
    assert theme == ["Dark", "Light", "Match the computer"]
    cleanup = rows["chat-history.storage-cleanup"]
    assert cleanup["control"]["type"] == "action" and cleanup["control"]["button"] == "Clean up"
    assert cleanup["group"] == "tidy"
    assert rows["speech.speed"]["control"]["format"] == "times"
    assert rows["chat-history.location"]["control"]["type"] == "readout"
    assert rows["chat-history.memories"]["section"] == "agent-identity"
    assert rows["appearance.audio-notifications"]["section"] == "sound"
    assert rows["appearance.keyboard-shortcuts"]["section"] == "shortcuts"
    for sid in ("chat-history.import", "chat-history.auto-titles", "chat-history.auto-delete",
                "appearance.theme", "appearance.accent"):
        assert rows[sid]["comingSoon"], "%s is not built yet and must say so" % sid
