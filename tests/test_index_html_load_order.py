"""index.html -- the page shell's load-order rules, as tests.

Each pair below was a "MUST load before" comment in index.html. Comments do
not fail a build; these do. The reason for each rule lives in
docs/Master-Project-Guide/rebuild/frontend/index-html.md.

Also pinned: the two slide-out panel shells are built by
js/components/slide-out-panels.js, which js/app.js imports before either owner,
and index.html stays under the sec-9 soft limit (the nightly found it at 893
lines on 2026-10-09; tests/sprint12.7/test_k4_prep_decomposition.py is the
original tripwire, this one sits beside every load-order change).
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "index.html").read_text(encoding="utf-8")
APP = (ROOT / "js" / "app.js").read_text(encoding="utf-8")

SRCS = re.findall(r'<script\b[^>]*\bsrc="([^"]+)"', HTML)

# (loads first, loads after) -- by script src
BEFORE = (
    ("https://cdn.tailwindcss.com", "js/tailwind-config.js"),
    ("js/components/turn-revert-scope.js", "js/components/hover-tray.js"),
    ("js/components/turn-revert-scope.js", "js/components/kebab-menu.js"),
    ("js/services/mode-catalogue.js", "js/ui/mode-control-hub.js"),
    ("js/ui/llm-controls-section.js", "js/ui/mode-control-hub.js"),
    ("js/ui/llm-controls-section.js", "js/components/settings-tabs/temperature-control.js"),
    ("js/components/settings-tabs/a3-overseer-settings.js", "js/components/settings-tabs/security-tab.js"),
    ("js/components/settings-tabs/security-alert.js", "js/components/settings-tabs/security-tab.js"),
    ("js/components/settings-tabs/security-warning-modal.js", "js/components/settings-tabs/security-tab.js"),
    ("js/components/session-identity.js", "js/components/active-grants-indicator.js"),
    ("js/components/session-identity.js", "js/components/audit-history-panel.js"),
    ("js/components/viewport-anchor.js", "js/components/active-grants-indicator.js"),
    ("js/components/viewport-anchor.js", "js/components/audit-history-panel.js"),
    ("js/services/model-pick-source.js", "js/services/chat-model-choice.js"),
    ("js/services/chat-model-choice.js", "js/components/chat-model-menu.js"),
    ("js/services/chat-model-choice.js", "js/app.js"),
    ("js/services/model-pick-source.js", "js/services/agent-roster.js"),
    ("js/services/model-pick-source.js", "js/components/chat-model-menu.js"),
    ("js/services/agent-roster.js", "js/components/chat-model-menu.js"),
    ("js/services/model-pick-source.js", "js/app.js"),
    ("js/components/ide-toolbar.js", "js/components/phone-mode-toggle.js"),
    ("js/components/phone-shell.js", "js/components/approval-pinned.js"),
    ("js/components/phone-shell.js", "js/components/phone-message-actions.js"),
    ("js/components/StatusIndicator.js", "js/bootstrap.js"),
    ("js/utils/ui-utilities.js", "js/bootstrap.js"),
    ("js/app.js", "js/bootstrap.js"),
)


def _loads(script_src, rule_src):
    # A CDN rule names a host (and path start): a pinned version or a query
    # still counts -- linkfix 554e44dcb pinned Tailwind to cdn.tailwindcss.com/3.4.17.
    # A local file must match exactly.
    if script_src == rule_src:
        return True
    return rule_src.startswith("https://") and script_src.startswith(
        (rule_src.rstrip("/") + "/", rule_src + "?"))


def _at(src):
    hits = [i for i, s in enumerate(SRCS) if _loads(s, src)]
    assert len(hits) == 1, "%s is loaded %d times, expected once" % (src, len(hits))
    return hits[0]


def test_every_must_load_before_rule_holds():
    broken = [(a, b) for a, b in BEFORE if not _at(a) < _at(b)]
    assert broken == [], "load order broken (first must load before second): %r" % broken


def test_the_rule_check_can_fail():
    # The check above is only worth something if it can see a wrong order.
    a, b = BEFORE[1]
    assert _at(a) < _at(b)
    assert not _at(b) < _at(a)


def test_no_inline_script_but_the_load_guard_and_the_shell_flag():
    inline = re.findall(r"<script\b(?![^>]*\bsrc=)([^>]*)>([\s\S]*?)</script>", HTML)
    kinds = []
    for attrs, body in inline:
        if 'id="hr-script-load-guard"' in attrs:
            kinds.append("guard")
        elif body.strip() == "if (window.__HYPERRELAY_SHELL__ === undefined) window.__HYPERRELAY_SHELL__ = true;":
            kinds.append("shell-flag")
        else:
            kinds.append(body.strip()[:60])
    assert kinds == ["guard", "shell-flag"], kinds


def test_the_slide_out_panels_are_built_before_their_owners_import():
    order = re.findall(r"^import\s+(?:[^'\"]*from\s+)?'([^']+)';", APP, re.M)
    shells = order.index("./components/slide-out-panels.js")
    for owner in ("./components/autopilot-panel.js",
                  "./components/orchestra/orchestra-panel.js",
                  "./components/orchestra/overtime-panel.js"):
        assert shells < order.index(owner), owner
    for panel_id in ("orchestra-panel", "autopilot-panel"):
        assert 'id="%s"' % panel_id not in HTML, "%s is markup again: built by slide-out-panels.js" % panel_id


def test_the_modal_root_is_a_direct_child_of_body():
    body = HTML.split("<body", 1)[1]
    depth = 0
    for tag in re.finditer(r"<(/?)div\b([^>]*)>", body):
        if tag.group(1):
            depth -= 1
            continue
        if 'id="modal-root"' in tag.group(2):
            assert depth == 0, "#modal-root is nested %d deep" % depth
            return
        depth += 1
    raise AssertionError("#modal-root not found")


@pytest.mark.gate  # LESSONS 109: every merge runs it (merge_check.PRODUCT_GUARDS)
def test_index_html_stays_under_the_soft_limit():
    lines = len(HTML.splitlines())
    assert lines < 700, "index.html has %d lines; decompose (CLAUDE.md sec-9), never exempt" % lines
