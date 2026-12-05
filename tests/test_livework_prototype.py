"""Structure tests for the live-work clickable prototype (livework-proto parts a, b1, b2, c1 and c2).

The prototype is one HTML design page and the folder beside it (persona a3: its style and one script file per part):
docs/PLANS/ide-product/design/2026-11-26-livework-prototype.html
docs/PLANS/ide-product/design/2026-11-26-livework-prototype/
Plan: docs/PLANS/ide-product/2026-11-26-livework-proto-the-whole-live-work-flow-as-one-clickable-page.md

Every test reads it through _page(): the page with each file it links put back in place, in link
order, so the tests see one document as before. They read it as text and as HTML (the standard library's
html.parser). They never start a browser; SUPERVISOR's look at 1280 and
390 px, light and dark, is the visual check. Each test is named after a row
of the plan's Inputs table, plus a few for the look (themes, status words,
motion, focus, touch targets). The small checker functions are also proven
against bad samples (test_checkers_catch_bad_samples), so a checker that
stops finding anything fails here.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "PLANS" / "ide-product" / "design" / "2026-11-26-livework-prototype.html"

SCREENS = ("chat", "tasks", "job", "plan", "loop", "changes", "settings")
SHEETS = ("checklist", "walkthrough", "inbox", "details")
STATUS_WORDS = {
    "needs": "Needs you",
    "working": "Working",
    "waiting": "Waiting",
    "checking": "Checking",
    "done": "Done",
    "failed": "Failed",
}
FONT_HOSTS = {"fonts.googleapis.com", "fonts.gstatic.com"}
NAMED_ROLES = {"button", "tab", "radio", "menuitem", "switch", "link"}


# ---------------------------------------------------------------- helpers

LOCAL_LINK = re.compile(
    r'<link rel="stylesheet" href="(?P<css>[^"]+\.css)">'
    r'|<script src="(?P<js>[^"]+\.js)"></script>')


def _assemble(page):
    """The page with every local file it links put back in place, in link order (persona a3).

    Returns (text, linked): text is the page as one document -- each local <link> becomes a
    <style> block and each local <script src> a <script> block holding that file -- and linked
    is the list of the files' paths relative to the page. Only files the page links are read;
    a linked file that is missing fails here, naming it."""
    assert page.is_file(), "the prototype file is missing: %s" % page
    text = page.read_text(encoding="utf-8")
    linked = []

    def put_back(m):
        rel = m.group("css") or m.group("js")
        if re.match(r"(?:[a-z]+:|//)", rel, re.I):
            return m.group(0)
        linked.append(rel)
        part = page.parent / rel
        assert part.is_file(), "the page links %s, which is missing" % rel
        body = part.read_text(encoding="utf-8")
        return "<style>\n%s</style>" % body if m.group("css") else "<script>\n%s</script>" % body

    return LOCAL_LINK.sub(put_back, text), linked


def _page():
    """The one way the tests read the prototype: the page plus every file it links, in link order."""
    return _assemble(PAGE)[0]


def _blocks(text, tag):
    return "\n".join(re.findall(r"<%s\b[^>]*>(.*?)</%s>" % (tag, tag), text, re.S | re.I))


def _script(text=None):
    return _blocks(_page() if text is None else text, "script")


def _style(text=None):
    return _blocks(_page() if text is None else text, "style")


class _Doc(HTMLParser):
    """Collects every static element: tag, attrs, and the text inside it."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
            "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self._open = []
        self._raw = 0

    def handle_starttag(self, tag, attrs):
        el = {"tag": tag, "attrs": dict(attrs), "text": ""}
        self.elements.append(el)
        if tag in ("script", "style"):
            self._raw += 1
        if tag not in self.VOID:
            self._open.append(el)

    def handle_startendtag(self, tag, attrs):
        self.elements.append({"tag": tag, "attrs": dict(attrs), "text": ""})

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._raw = max(0, self._raw - 1)
        for i in range(len(self._open) - 1, -1, -1):
            if self._open[i]["tag"] == tag:
                del self._open[i:]
                break

    def handle_data(self, data):
        if self._raw:
            return
        for el in self._open:
            el["text"] += data


def _doc(text=None):
    d = _Doc()
    d.feed(_page() if text is None else text)
    return d.elements


def _ids(elements):
    return [e["attrs"].get("id") for e in elements if e["attrs"].get("id")]


def _fixed_width_rules(css):
    """Rules on html/body that pin a pixel width (a sideways-scroll risk)."""
    bad = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        names = [s.strip() for s in sel.split(",")]
        if not any(re.fullmatch(r"(html|body)(\s*,?\s*(html|body))*", n) for n in names):
            continue
        if re.search(r"(?<![-\w])(min-)?width\s*:\s*\d{3,}px", body):
            bad.append(sel.strip())
    return bad


def _outside_hosts(text):
    hosts = set()
    for url in re.findall(r"(?:https?:)?//([a-z0-9.-]+\.[a-z]{2,})", text, re.I):
        hosts.add(url.lower())
    return hosts - FONT_HOSTS


def _unnamed_controls(elements, script):
    """Controls with no visible text, no aria-label and no aria-labelledby."""
    bad = []
    labelled = {e["attrs"].get("for") for e in elements if e["tag"] == "label"}
    for e in elements:
        a = e["attrs"]
        is_control = e["tag"] in ("button", "a", "select", "textarea") or (
            e["tag"] == "input" and a.get("type") != "hidden") or a.get("role") in NAMED_ROLES
        if not is_control:
            continue
        named = (e["text"].strip() or a.get("aria-label", "").strip()
                 or a.get("aria-labelledby") or (a.get("id") and a.get("id") in labelled))
        if not named:
            bad.append("%s %s" % (e["tag"], a))
    for attrs, inner in re.findall(r"<button\b([^>]*)>(.*?)</button>", script, re.S):
        visible = re.sub(r"<[^>]+>", "", inner).strip()
        if not visible and "aria-label" not in attrs:
            bad.append("script button %s" % attrs.strip()[:80])
    return bad


def _unwrapped_storage(script):
    """localStorage uses outside the two try/catch-wrapped helpers."""
    total = len(re.findall(r"\blocalStorage\b", script))
    inside = 0
    for name in ("storeGet", "storeSet"):
        m = re.search(r"function %s\([^)]*\)\s*\{(.*?)\n\}" % name, script, re.S)
        if m:
            body = m.group(1)
            if "try" in body and "catch" in body:
                inside += len(re.findall(r"\blocalStorage\b", body))
    return total - inside


# ---------------------------------------------------------------- the Inputs table

def test_proto_view_switch_present():
    els = _doc()
    views = {e["attrs"].get("data-view"): e for e in els
             if e["tag"] == "button" and e["attrs"].get("data-view")}
    assert set(views) == {"desktop", "phone"}
    assert views["desktop"]["text"].strip() == "Desktop"
    assert views["phone"]["text"].strip() == "Phone"
    for e in views.values():
        assert "aria-pressed" in e["attrs"], "the view switch says which one is on"


def test_proto_default_view_by_width():
    js = _script()
    assert re.search(r"const FORMS\s*=\s*\[\s*'desktop'\s*,\s*'phone'\s*\]", js)
    m = re.search(r"function pickInitialForm\(\)\s*\{(.*?)\n\}", js, re.S)
    assert m, "pickInitialForm() decides the opening view"
    body = m.group(1)
    assert "FORMS.includes(" in body, "a stored value is used only when it is a real choice"
    assert re.search(r"innerWidth\s*<\s*700\s*\?\s*'phone'\s*:\s*'desktop'", body), \
        "with no stored choice: Phone under 700 px, else Desktop"
    assert re.search(r"pickInitialForm\(\)", js.replace(m.group(0), "")), "it is called"


def test_proto_no_fixed_width_body():
    text = _page()
    assert re.search(r'<meta name="viewport" content="width=device-width, initial-scale=1', text)
    assert _fixed_width_rules(_style()) == []
    js = _script()
    m = re.search(r"function fitFrame\(\)\s*\{(.*?)\n\}", js, re.S)
    assert m, "fitFrame() scales the frame to the window"
    assert "Math.min(1," in m.group(1) and "scale(" in m.group(1)
    assert re.search(r"addEventListener\('resize'", js), "it re-fits on resize"


def test_proto_storage_wrapped():
    js = _script()
    assert len(re.findall(r"\blocalStorage\b", js)) >= 2, "the choice is kept"
    assert _unwrapped_storage(js) == 0
    assert "sessionStorage" not in js and "indexedDB" not in js


def test_proto_sample_banner():
    text = _page()
    assert re.search(r"Sample data (--|\u2014|&mdash;) a design prototype", text)


def test_proto_empty_states_named():
    text = _page()
    for words in ("No checklist yet", "No jobs yet", "This game plan has no jobs yet"):
        assert words in text, words
    js = _script()
    checklist = re.search(r"function checklistHtml\(j\)\s*\{(.*?)\n\}", js, re.S)
    assert checklist and "if (!n)" in checklist.group(1) and "No checklist yet" in checklist.group(1), \
        "a job with no steps shows its own empty checklist"
    tasks = re.search(r"function renderTasks\(\)\s*\{(.*?)\n\}", js, re.S)
    assert tasks and "No jobs yet" in tasks.group(1)
    plan = re.search(r"function renderPlan\(\)\s*\{(.*?)\n\}", js, re.S)
    assert plan and "This game plan has no jobs yet" in plan.group(1)
    samples = {e["attrs"].get("data-sample") for e in _doc() if e["tag"] == "button"}
    assert {"today", "empty", "big"} <= samples
    assert re.search(r"const BIG_PLAN_SIZE\s*=\s*30\b", _script())


def test_proto_play_ends_at_done():
    js = _script()
    step = re.search(r"function stepRun\(\)\s*\{(.*?)\n\}", js, re.S)
    assert step, "stepRun() is the one place Play moves forward"
    assert "Math.min(run.tick + 1, TIMELINE.length - 1)" in step.group(1)
    assert re.search(r"tick\s*>=\s*TIMELINE\.length - 1", step.group(1)), "Play stops at the last step"
    m = re.search(r"const TIMELINE\s*=\s*\[(.*?)\n\];", js, re.S)
    assert m, "the Play run is one TIMELINE literal"
    statuses = re.findall(r"status:\s*'(\w+)'", m.group(1))
    assert len(statuses) >= 8 and statuses[-1] == "done"
    assert "needs" in statuses, "a needs-you question appears during the run"


def test_proto_play_reset():
    els = _doc()
    reset = [e for e in els if e["attrs"].get("id") == "play-reset"]
    assert reset and reset[0]["tag"] == "button" and "Reset" in reset[0]["text"]
    m = re.search(r"function resetRun\(\)\s*\{(.*?)\n\}", _script(), re.S)
    assert m and "run.tick = 0" in m.group(1) and "run.answer = null" in m.group(1)


def test_proto_every_screen_reachable():
    els = _doc()
    ids = _ids(els)
    goes = {e["attrs"].get("data-go") for e in els}
    sheets = {e["attrs"].get("data-sheet") for e in els}
    for s in SCREENS:
        assert ids.count("screen-" + s) == 1, "screen-%s is missing" % s
        assert s in goes, "nothing opens screen-%s" % s
    for s in SHEETS:
        assert ids.count("sv-" + s) == 1, "sv-%s is missing" % s
        assert s in sheets, "nothing opens sheet %s" % s


def test_proto_one_sheet_at_a_time():
    els = _doc()
    dialogs = [e for e in els if e["attrs"].get("role") == "dialog"]
    assert len(dialogs) == 1 and dialogs[0]["attrs"].get("id") == "sheet"
    js = _script()
    m = re.search(r"function openSheet\(name[^)]*\)\s*\{(.*?)\n\}", js, re.S)
    assert m, "openSheet() is the one way a sheet opens"
    assert "createElement" not in m.group(1), "a sheet is shown, never added"
    assert re.search(r"S\.sheet\s*===\s*name", m.group(1)), "opening the open sheet again is a no-op"


def test_proto_controls_named():
    els = _doc()
    assert len([e for e in els if e["tag"] == "button"]) >= 30
    assert _unnamed_controls(els, _script()) == []


def test_proto_no_outside_hosts():
    text = _page()
    assert _outside_hosts(text) == set()
    js = _script()
    for call in ("fetch(", "XMLHttpRequest", "WebSocket", "EventSource", "import("):
        assert call not in js, call
    assert not re.search(r"<script\b[^>]*\bsrc=", text, re.I)
    assert not re.search(r"<img\b[^>]*\bsrc=\"(?!data:)", text, re.I)


def test_proto_size_cap():
    # part b, the one app: the cap rose from 400 KB to 700 KB; part c, the polish round: 900 KB (plan, part c);
    # part e2, the context wheel and the cache line: 1,000 KB (plan, part e, the size-cap paragraph)
    # part e3, chats as tabs and drag and drop: the same 1,000 KB cap (885 KB at e3)
    # part e4, drag a chat to a side, the whole pane composer, the meters: the same 1,000 KB cap
    # part ps, Persona (persona a): 1,200 KB -- the part draws three doors and 29 states and weighs about 150 KB
    # (the page was 963 KB before it); raised by the worker, named in the handback for SUPERVISOR to rule on
    assert PAGE.stat().st_size < 1200 * 1024


def test_proto_font_fallbacks():
    css = _style()
    stacks = re.findall(r"--font-[a-z]+\s*:\s*([^;]+);", css)
    assert any("Inter" in s for s in stacks)
    for s in stacks:
        last = s.split(",")[-1].strip()
        assert last in ("sans-serif", "monospace"), s
    for decl in re.findall(r"font-family\s*:\s*([^;}]+)", css):
        assert decl.strip().startswith("var(--font-") or decl.strip() == "inherit", decl


# ---------------------------------------------------------------- the look

def _theme_tokens(css, theme):
    m = re.search(r'\[data-theme="%s"\]\s*\{([^}]*)\}' % theme, css)
    assert m, "theme %s is missing" % theme
    return set(re.findall(r"(--[a-z0-9-]+)\s*:", m.group(1)))


def test_proto_both_themes_designed():
    css = _style()
    dark, light = _theme_tokens(css, "dark"), _theme_tokens(css, "light")
    assert len(dark) >= 20 and dark == light, sorted(dark ^ light)
    assert "invert(" not in css, "light is designed, not inverted"
    assert re.search(r"--accent\s*:\s*#8b5cf6", css), "the IDE's violet accent"


def test_proto_six_status_words():
    js, css = _script(), _style()
    m = re.search(r"const STATUS\s*=\s*\{(.*?)\n\};", js, re.S)
    assert m
    found = dict(re.findall(r"(\w+):\s*\{\s*word:\s*'([^']+)'", m.group(1)))
    assert found == STATUS_WORDS
    for key in STATUS_WORDS:
        assert re.search(r"%s:\s*\{\s*word:\s*'[^']+',\s*icon:\s*I\.\w+" % key, m.group(1)), key
        for theme in ("dark", "light"):
            assert "--st-" + key in _theme_tokens(css, theme), (key, theme)
    badge = re.search(r"function statusBadge\([^)]*\)\s*\{(.*?)\n\}", js, re.S)
    assert badge and ".icon" in badge.group(1) and ".word" in badge.group(1)


def test_proto_reduced_motion():
    css, js = _style(), _script()
    m = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n\}", css, re.S)
    assert m and "animation" in m.group(1)
    assert "matchMedia('(prefers-reduced-motion: reduce)')" in js


def test_proto_focus_visible():
    assert re.search(r":focus-visible\s*\{[^}]*outline:\s*2px solid", _style())


def test_proto_phone_touch_targets():
    css = _style()
    assert re.search(r"--tap\s*:\s*44px", css)
    assert re.search(r'\[data-form="phone"\][^{]*button[^{]*\{[^}]*min-height:\s*var\(--tap\)', css)


# ---------------------------------------------------------------- the checkers, proven

def test_checkers_catch_bad_samples():
    assert _fixed_width_rules("body { min-width: 1280px; }") == ["body"]
    assert _fixed_width_rules("html, body { width: 1280px }") == ["html, body"]
    assert _fixed_width_rules("body { max-width: 100%; }") == []
    assert _fixed_width_rules(".frame { width: 1280px }") == []
    assert _outside_hosts('<img src="https://cdn.example.com/a.png">') == {"cdn.example.com"}
    assert _outside_hosts('<link href="https://fonts.googleapis.com/css2?family=Inter">') == set()
    bad = _unnamed_controls(_doc('<button class="x"><svg></svg></button>'), "")
    assert len(bad) == 1
    assert _unnamed_controls(_doc('<button aria-label="Close"><svg></svg></button>'), "") == []
    assert len(_unnamed_controls([], '<button class="y"><svg></svg></button>')) == 1
    assert _unnamed_controls([], '<button class="y">${label}</button>') == []
    wrapped = "function storeGet(k) {\n  try { return localStorage.getItem(k); } catch (e) { return null; }\n}"
    assert _unwrapped_storage(wrapped) == 0
    assert _unwrapped_storage(wrapped + "\nlocalStorage.setItem('a', 1);") == 1


# ---------------------------------------------------------------- part b1: the one app (shell and chats)
# Plan: Part b, sheet livework-proto-b1 (B1-B7) and the part b Inputs table rows for b1.

PLACES = ("chats", "tasks", "files", "loop", "settings")
PLACE_WORDS = {"chats": "Chats", "tasks": "Tasks", "files": "Files", "loop": "Loop", "settings": "Settings"}
A_PLACE = {"chat": "chats", "job": "chats", "tasks": "tasks", "changes": "files",
           "plan": "loop", "loop": "loop", "settings": "settings"}


def _fn(js, name):
    """The body of a top-level function (it ends at a closing brace in column 0)."""
    m = re.search(r"function %s\([^)]*\)\s*\{(.*?)\n\}" % name, js, re.S)
    assert m, "function %s() is missing" % name
    return m.group(1)


def _const(js, name):
    m = re.search(r"const %s\s*=\s*(.*?);\n" % name, js, re.S)
    assert m, "const %s is missing" % name
    return m.group(1)


def test_proto_b_places():
    els = _doc()
    for cls in ("nav-item", "tab"):
        found = {}
        for e in els:
            a = e["attrs"]
            if e["tag"] == "button" and a.get("data-place") and cls in a.get("class", "").split():
                found[a["data-place"]] = e["text"].strip()
        assert set(found) == set(PLACES), (cls, sorted(found))
        for k, word in PLACE_WORDS.items():
            assert found[k].startswith(word), (cls, k, found[k])
    ids = _ids(els)
    assert "nav-chats-dot" in ids and "tab-chats-dot" in ids, "a needs-you dot on Chats, desktop and phone"
    assert re.search(r"\.tabs\s*\{[^}]*repeat\(5,", _style()), "the phone bar holds the five places"
    js = _script()
    dots = _fn(js, "renderChrome")
    assert "nav-chats-dot" in dots and "tab-chats-dot" in dots and "needsCount()" in dots


def test_proto_b_every_a_screen_kept():
    els = _doc()
    by_id = {e["attrs"].get("id"): e for e in els if e["attrs"].get("id")}
    for s, place in A_PLACE.items():
        sec = by_id.get("screen-" + s)
        assert sec is not None and sec["tag"] == "section", s
        assert sec["attrs"].get("data-place") == place, (s, sec["attrs"].get("data-place"))
    for s in SHEETS:
        assert "sv-" + s in by_id, s
    text = _page()
    loop_nav = re.search(r'<div class="subnav" id="subnav-loop"(.*?)</div>\s*</div>', text, re.S)
    assert loop_nav, "the Loop place has a sub-nav: Plan, Builder, Run"
    for go in ('data-go="plan"', 'data-go="loop" data-lm="design"', 'data-go="loop" data-lm="run"'):
        assert go in loop_nav.group(1), go
    files_nav = re.search(r'<div class="subnav" id="subnav-files"(.*?)</div>\s*</div>', text, re.S)
    assert files_nav and 'data-go="changes"' in files_nav.group(1) and 'data-go="files"' in files_nav.group(1)
    js = _script()
    place_of = dict(re.findall(r"(\w+):\s*'(\w+)'", _const(js, "PLACE_OF")))
    for s, place in A_PLACE.items():
        assert place_of.get(s) == place, (s, place_of.get(s))


def test_proto_b_loop_mode_switch():
    els = _doc()
    sw = [e for e in els if e["attrs"].get("id") == "loop-switch"]
    assert sw and sw[0]["tag"] == "button" and sw[0]["attrs"].get("role") == "switch"
    assert "aria-checked" in sw[0]["attrs"] and "Loop" in sw[0]["text"]
    js = _script()
    body = _fn(js, "setLoopMode")
    assert "storeSet('loop'" in body
    shown = _fn(js, "tabsShown")
    assert "S.loopOn" in shown, "Loop mode off: your chats only"
    assert "palette" in {e["attrs"].get("data-act") for e in els}, "the top bar has the command palette button"


def test_proto_b_no_chats_state():
    text = _page()
    sec = re.search(r'<section class="screen" id="screen-nochat"(.*?)</section>', text, re.S)
    assert sec and "No chats open" in sec.group(1)
    assert re.search(r'data-pop="newchat"[^>]*>[^<]*(<span[^>]*></span>)?\s*New chat', sec.group(1))
    js = _script()
    assert "'nochat'" in _fn(js, "closeTab"), "closing the last tab leaves the empty state"
    assert "'nochat'" in _fn(js, "screenForChat")


def test_proto_b_many_tabs():
    # part e3 (E14) reverses the "N more" cap: every tab is in the strip, which scrolls; the list button finds any
    css, js = _style(), _script()
    assert re.search(r"\.tabstrip\s*\{[^}]*overflow-x:\s*auto", css), "the strip scrolls"
    body = _fn(js, "renderTabs")
    assert "mainKeys()" in body and "keepInView(" in body, "every tab shows; the active one stays in view"
    assert "tabsOverflow" not in js and "moreTabsHtml" not in js
    assert "S.activeChat" in _fn(js, "tabsShown"), "the tab in view is never hidden"


def test_proto_b_split_needs_width():
    # part e3 (E13, E16) reverses the 1280 px rule: Split right asks for room by the chat's reading width instead
    js = _script()
    sw = _fn(js, "splitWhy")
    assert "S.form !== 'desktop'" in sw and "splitNoWhy(" in sw
    assert "paneFits(S.layout, key)" in _fn(js, "splitNoWhy"), "no room for a chat's reading width: Split right is off"
    els = _doc()
    btn = [e for e in els if e["attrs"].get("id") == "split-btn"]
    assert btn and btn[0]["attrs"].get("aria-describedby") == "split-why"
    tabs = _fn(js, "renderTabs")
    assert "splitWhy(" in tabs and "aria-disabled" in tabs, "the reason is said beside the button"
    wins = {e["attrs"].get("data-win") for e in els if e["tag"] == "button"}
    assert {"1280", "1024"} <= wins


def test_proto_b_reopen_same_chat():
    js = _script()
    body = _fn(js, "openChat")
    for bad in ("Date.now", "newChatId", "push({"):
        assert bad not in body, bad
    hist = _fn(js, "historyHtml")
    assert 'data-act="reopen"' in hist and "data-chat=\"${c.id}\"" in hist
    assert re.search(r"reopen:\s*\(t\)\s*=>\s*openChat\(t\.dataset\.chat\)", js)


def test_proto_b_one_tab_per_chat():
    # part e3 (E13): one tab per chat in the whole window, kept by the one open rule
    js = _script()
    assert "openKey(chatKey(id), how)" in _fn(js, "openChat")
    assert "taken" in _fn(js, "cleanPane"), "a chat stored in two panes keeps one tab"


def test_proto_b_kind_icon_and_word():
    js = _script()
    # part e1 (E5) renamed the kinds by group: the LA 21:51 found "Yours" confusing; GROUPS replaces KINDS
    kinds = _const(js, "GROUPS")
    assert re.search(r"chats:\s*\{\s*name:\s*'Chats',\s*word:\s*'Chat',[^}]*icon:\s*I\.chat", kinds)
    assert re.search(r"loop:\s*\{\s*name:\s*'Loop',\s*word:\s*'Loop',[^}]*icon:\s*I\.loop", kinds)
    tag = _fn(js, "kindTag")
    assert ".icon" in tag and ".word" in tag
    for name in ("tabHtml", "sideChatRow", "switcherHtml"):
        assert "kindTag(" in _fn(js, name), name


def test_proto_b_archive_empty():
    body = _fn(_script(), "renderArchive")
    assert "if (!list.length)" in body and "No archived chats" in body


def test_proto_b_archive_many():
    js = _script()
    assert int(_const(js, "BIG_ARCHIVE_SIZE")) == 200
    page = int(_const(js, "ARCHIVE_PAGE"))
    assert 10 <= page < 200
    body = _fn(js, "renderArchive")
    assert "list.length" in body and "ARCHIVE_PAGE" in body and "S.archShown" in body
    assert "BIG_ARCHIVE_SIZE" in _fn(js, "archivedList")


def test_proto_b_your_chats_never_archived():
    js = _script()
    body = _fn(js, "archiveChat")
    assert "c.kind !== 'worker'" in body
    menu = _fn(js, "chatMenuItems")
    head, sep, rest = menu.partition("if (c.kind === 'worker') {")
    assert sep, "the worker branch is first"
    worker_part, sep2, your_part = rest.partition("return items;")
    assert sep2 and "'archive'" in worker_part
    assert "'archive'" not in your_part, "a your-chat menu has no Archive item"
    assert "'archive'" not in head


def test_proto_b_archive_restore():
    js = _script()
    row = _fn(js, "archiveRow")
    assert 'id="arch-restore-${' in row and 'data-act="restore"' in row and "Restore" in row
    body = _fn(js, "restoreChat")
    assert "S.restored[id] = true" in body
    assert "sort((a, b) => a.order - b.order)" in _fn(js, "workerChats"), "back in its old place"
    assert re.search(r"restore:\s*\(t\)\s*=>\s*restoreChat\(t\.dataset\.chat\)", js)


def test_proto_b_empty_confirm_once():
    js = _script()
    ask = _fn(js, "askEmpty")
    assert re.search(r"if \(S\.confirmEmpty\)\s*\{[^}]*return;", ask), "a second press keeps one confirm"
    do = _fn(js, "doEmpty")
    assert do.strip().startswith("if (!S.confirmEmpty) return;"), "a second Empty does nothing"
    cancel = _fn(js, "cancelEmpty")
    assert "S.confirmEmpty = false" in cancel and "S.gone" not in cancel, "cancel removes nothing"


def test_proto_b_empty_confirm_words():
    body = _fn(_script(), "emptyConfirmHtml")
    assert "cannot be undone" in body and "${n}" in body
    assert 'data-act="empty-yes"' in body and 'data-act="empty-no"' in body


def test_proto_b_cli_not_linked():
    js = _script()
    body = _fn(js, "cliNotLinkedHtml")
    assert "not linked" in body and "Check again" in body and "sign in" in body
    assert "!S.ccLinked" in _fn(js, "renderCli")


def test_proto_b_cli_ended():
    js = _script()
    assert re.search(r"Session ended (--|\u2014) start a new one", js)
    assert 'data-act="cli-restart"' in _fn(js, "cliEndedHtml")


def test_proto_b_cli_long():
    js = _script()
    assert int(_const(js, "CLI_LONG_SIZE")) >= 40
    chat = _fn(js, "cliChatHtml")
    assert 'data-act="clifold"' in chat, "the chat view folds tool lines"
    assert 'data-act="jump"' in chat, "jump-to-latest on a long transcript"
    assert "CLI_LONG_SIZE" in _fn(js, "cliHistory")


def test_proto_b_cli_later_disabled():
    js = _script()
    be = _const(js, "BACKENDS")
    for name in ("Codex", "Antigravity"):
        assert re.search(r"name:\s*'%s'[^}]*later:\s*true" % name, be), name
    row = _fn(js, "backendRow")
    assert 'disabled aria-disabled="true"' in row and "Coming later" in row


def test_proto_b_cli_asleep():
    els = _doc()
    pcs = {e["attrs"].get("data-pc") for e in els if e["tag"] == "button"}
    assert {"awake", "asleep"} <= pcs
    js = _script()
    body = _fn(js, "cliAsleepHtml")
    assert "PC asleep" in body and "last seen" in body
    assert "S.pc === 'asleep'" in _fn(js, "cliChatHtml")


def test_proto_b_two_cli_seats():
    js = _script()
    chats = _const(js, "YOUR_CHATS")
    sessions = re.findall(r"backend:\s*'cc',[^}]*session:\s*'([^']+)'", chats)
    assert len(sessions) >= 2 and len(set(sessions)) == len(sessions), sessions
    assert "c.session" in _fn(js, "termHtml") and "c.session" in _fn(js, "cliHeadHtml")


def test_proto_b_cli_prompt_shows_command():
    body = _fn(_script(), "cliPromptHtml")
    assert re.search(r"<code[^>]*>\$\{esc\(p\.cmd\)\}</code>", body), "the exact command shows"
    assert body.count('data-act="cli-answer"') >= 2 and ">Yes" in body and ">No" in body


def test_proto_b_remote_tip_once():
    js = _script()
    assert "You can also reach this chat from the Claude app's Remote Control" in js
    tip = _fn(js, "cliTipHtml")
    assert "S.ccTipSeen" in tip and "S.form !== 'phone'" in tip and "Got it" in tip
    assert re.search(r"'tip-ok':\s*\(\)\s*=>\s*\{[^}]*S\.ccTipSeen = true;[^}]*storeSet\('cc-tip'", js)
    assert "Also open in the Claude app" in _fn(js, "chatMenuItems")


def test_proto_b_picker_unknown_model():
    js = _script()
    models = re.findall(r"id:\s*'([\w.-]+)'", _const(js, "MODELS"))
    profiles = set(re.findall(r"'([\w.-]+)':\s*\{\s*efforts:", _const(js, "PROFILES")))
    assert [m for m in models if m not in profiles], "one sample model has no profile"
    floor = _const(js, "SAFE_FLOOR")
    assert re.search(r"efforts:\s*\[\]", floor) and re.search(r"thinking:\s*false", floor)
    assert "PROFILES[" in _fn(js, "profileFor") and "SAFE_FLOOR" in _fn(js, "profileFor")
    pick = _fn(js, "pickerHtml") + _fn(js, "pickerSettingsHtml")  # d1: D6 moved the settings rows into pickerSettingsHtml
    assert "p.thinking ?" in pick, "a thinking row only when the profile has it"


def test_proto_b_picker_one_level():
    js = _script()
    levels = re.findall(r"efforts:\s*\[([^\]]*)\]", _const(js, "PROFILES"))
    assert any(len(re.findall(r"'[^']+'", lv)) == 1 for lv in levels), "a one-level sample model"
    assert any(len(re.findall(r"'[^']+'", lv)) > 1 for lv in levels)
    assert "p.efforts.length > 1 ?" in _fn(js, "pickerSettingsHtml")  # d1: D6 moved the effort row
    assert "p.efforts.length > 1" in _fn(js, "chipLabel")


def test_proto_b_picker_defaults():
    js = _script()
    back = _fn(js, "backToDefault")
    assert "delete S.chatModel[" in back
    save = _fn(js, "saveAsDefault")
    # part d3 moved the one saved default onto the chat's entry: Make default writes the entry, never a global
    assert "e.model = " in save and "e.set = " in save and "S.modelDefault" not in js
    setm = _fn(js, "setChatModel")
    assert "S.chatModel[id] =" in setm
    assert "e.set =" not in setm and "S.entries" not in setm, "a chat change stays in that chat"


def test_proto_b_queue_take_back():
    body = _fn(_script(), "takeBack")
    assert "#p-input" in body and "#job-input" in body
    assert re.search(r"ta\.value = ta\.value\.trim\(\) \?", body), "the words go back in the box"


def test_proto_b_stream_same_on_phone():
    js = _script()
    step = _fn(js, "streamStep")
    for bad in ("S.form", "'phone'", "'desktop'"):
        assert bad not in step, "the stream is the same code on both forms: %s" % bad
    assert "streamHtml(" in _fn(js, "entryHtml") and "streamHtml(" in _fn(js, "pTurnHtml")
    assert "streamHtml(" in _fn(js, "cliChatHtml")
    text = _page()
    for sec in ("screen-job", "screen-pchat", "screen-chat"):
        m = re.search(r'<section class="screen" id="%s"(.*?)</section>' % sec, text, re.S)
        assert m and 'data-act="jump"' in m.group(1), sec
    assert "reduceMotion.matches" in _fn(js, "startStream")


def test_proto_b_link_to_loop():
    js = _script()
    assert "'Fig Loop'" in _const(js, "LOOPS")
    assert re.search(r"id:\s*'sup',[^}]*loop:\s*'Fig Loop'", _const(js, "YOUR_CHATS"))
    menu = _fn(js, "chatMenuItems")
    assert "Link to a loop" in menu and "Unlink" in menu
    assert "c.loop = " in _fn(js, "linkChat") and "c.loop = null" in _fn(js, "unlinkChat")
    assert "c.loop" in _fn(js, "loopChip")


def test_proto_b_seat_backends():
    js = _script()
    seats = _fn(js, "seatList")
    for name in ("Supervisor", "Worker 1", "Worker 2", "Worker 3", "Merge"):
        assert "'%s'" % name in seats, name
    be = _const(js, "BACKENDS")
    assert "id: 'hr'" in be and "id: 'cc'" in be
    term = _fn(js, "termHtml")
    assert "term-bar" in term and "cursor" in term and 'role="separator"' in term
    head = _fn(js, "cliHeadHtml")
    assert "Chat view" in head and "Terminal" in head
    keys = _const(js, "TERM_KEYS")
    for k in ("Esc", "Tab", "Ctrl+C", "Left", "Up", "Down", "Right"):
        assert "'%s'" % k in keys, k
    assert "Add a Claude Code chat" in js


def test_b_checkers_catch_bad_samples():
    assert _fn("function a(x) {\n  return 1;\n}", "a").strip() == "return 1;"
    assert _const("const N = 5;\n", "N") == "5"
    try:
        _fn("function b() {\n}", "a")
    except AssertionError:
        pass
    else:
        raise AssertionError("_fn finds a missing function")


# ---------------------------------------------------------------- part b2: files, settings and the coverage page
# Plan: Part b, sheet livework-proto-b2 (B8-B10) and the part b Inputs table rows for b2. The settings and coverage
# tests read the inventory file itself, so an inventory edit the page does not follow goes red here.

INVENTORY = ROOT / "docs" / "PLANS" / "ide-product" / "design" / "2026-11-26-ide-inventory-today.md"
_PAREN = re.compile(r"\s*\(([^()]*)\)")
_Q = r"'((?:[^'\\]|\\.)*)'"


def _inventory():
    assert INVENTORY.is_file(), "the inventory file is missing: %s" % INVENTORY
    return INVENTORY.read_text(encoding="utf-8")


def _strip_refs(text):
    """Drops the doc pointers in parentheses (a path, a .md or a .js name); every other aside stays."""
    return _PAREN.sub(lambda m: "" if re.search(r"/|\.md\b|\.js\b", m.group(1)) else m.group(0), text)


def _clean(text):
    return " ".join(_strip_refs(text).split()).rstrip(" .;")


def _top_split(text, sep=";"):
    """Splits on sep where it is not inside parentheses."""
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p for p in parts if p.strip()]


def _inventory_blocks(md):
    """(section, text) per bullet or paragraph; section is the heading's number, or 'gaps'."""
    out = []
    for chunk in re.split(r"^## ", md, flags=re.M)[1:]:
        head, _, body = chunk.partition("\n")
        m = re.match(r"(\d+)\.", head)
        sec = m.group(1) if m else ("gaps" if head.lower().startswith("gaps") else None)
        assert sec, "an inventory heading this test does not know: %s" % head
        cur = []
        for line in body.splitlines() + [""]:
            if line.startswith("- ") or not line.strip():
                if cur:
                    out.append((sec, " ".join(cur)))
                cur = [line[2:].strip()] if line.startswith("- ") else []
            else:
                cur.append(line.strip())
    return out


def _inventory_items(md):
    """Every inventory item as (section, text): each bullet or paragraph split at its top-level semicolons;
    in section 5 each numbered settings section starts a new item; the gaps are one item per gap."""
    items = []
    for sec, text in _inventory_blocks(md):
        pieces = re.split(r"\s+(?=\d{1,2}\. [A-Z])", text) if sec == "5" else [text]
        for piece in pieces:
            for part in _top_split(piece):
                item = _clean(part)
                if item:
                    items.append((sec, item))
    return items


def _settings_sections_inv(md):
    """The numbered settings sections of inventory section 5: [(name, text)]."""
    text = " ".join(t for s, t in _inventory_blocks(md) if s == "5")
    found = []
    for piece in re.split(r"\s+(?=\d{1,2}\. [A-Z])", text):
        m = re.match(r"(\d{1,2})\. ([^:]+):\s*(.*)", piece)
        if m:
            found.append((m.group(2).strip(), m.group(3)))
    return found


def _unbuilt(text):
    """The phrases marked [UNBUILT] in one settings section's text."""
    return [p.strip() for p in re.findall(r"([^,;:(]+?)\s*\[UNBUILT\]", text)]


def _list_literal(js, name):
    m = re.search(r"const %s\s*=\s*\[(.*?)\n\];" % name, js, re.S)
    assert m, "const %s = [ ... ]; is missing" % name
    return m.group(1)


def _settings(js):
    secs = []
    for line in _list_literal(js, "SETTINGS").splitlines():
        s = re.search(r"\{\s*id:\s*'([\w-]+)',\s*name:\s*%s" % _Q, line)
        if s and "rows:" in line:
            secs.append({"id": s.group(1), "name": s.group(2).replace("\\'", "'"), "rows": []})
            continue
        r = re.search(r"\{\s*id:\s*'([\w.-]+)',\s*label:\s*%s" % _Q, line)
        if r:
            assert secs, "a settings row before any section: %s" % line.strip()[:80]
            secs[-1]["rows"].append({"id": r.group(1), "label": r.group(2).replace("\\'", "'"),
                                     "planned": "planned: true" in line, "src": line})
    return secs


def _coverage(js):
    rows = []
    for line in _list_literal(js, "COVERAGE").splitlines():
        if "item:" not in line:
            continue
        sec = re.search(r"sec:\s*'(\w+)'", line)
        item = re.search(r"item:\s*`([^`]*)`", line)
        assert sec and item, "a coverage line without sec or item: %s" % line.strip()[:80]

        def get(k):
            m = re.search(r"\b%s:\s*%s" % (k, _Q), line)
            return m.group(1) if m else None
        rows.append({"sec": sec.group(1), "item": " ".join(item.group(1).split()), "at": get("at"),
                     "view": get("view"), "set": get("set"), "later": get("later"), "why": get("why")})
    return rows


def _static_ids():
    return set(_ids(_doc()))


def test_proto_b_no_folder():
    js = _script()
    body = _fn(js, "noFolderHtml")
    assert "No folder open" in body and 'data-pop="openfolder"' in body and "Open folder" in body
    assert "if (!S.folder)" in _fn(js, "renderFiles")
    assert "S.folder = s === 'empty' ? null" in _fn(js, "setSample"), "the empty sample has no folder open"
    pick = _fn(js, "openFolderHtml")
    assert "RECENT_PROJECTS" in pick and 'data-act="open-folder"' in pick, "a folder picker inside the page"


def test_proto_b_binary_file():
    js = _script()
    assert re.search(r"kind:\s*'binary'", _list_literal(js, "FILE_TREE"))
    cant = _fn(js, "cantShowHtml")
    assert "Can't show this file" in cant and "f.kind === 'binary'" in cant
    assert "cantShowHtml(" in _fn(js, "editorBodyHtml") and "cantShowHtml(" in _fn(js, "viewerHtml")


def test_proto_b_phone_big_file():
    js = _script()
    assert int(_const(js, "BIG_FILE_LINES")) == 5000
    assert int(_const(js, "PHONE_PREVIEW_LINES")) == 400
    assert re.search(r"kind:\s*'big'", _list_literal(js, "FILE_TREE"))
    view = _fn(js, "viewerHtml")
    assert "PHONE_PREVIEW_LINES" in view and "Open on the PC" in view
    assert "BIG_FILE_LINES" in _fn(js, "fileText"), "the big file really has 5,000 lines"


def test_proto_b_modified_dot():
    js, css = _script(), _style()
    tab = _fn(js, "fileTabHtml")
    assert "S.fDirty[" in tab and "mdot" in tab and "not saved" in tab
    assert re.search(r"\.mdot\s*\{", css)
    edit = _fn(js, "onCodeInput")
    assert "S.fDirty[" in edit and "S.fText[" in edit
    assert "onCodeInput(" in js.replace(_fn(js, "onCodeInput"), ""), "the editor's typing reaches it"


def test_proto_b_one_tab_per_file():
    js = _script()
    body = _fn(js, "openTab")
    assert "if (!S.fTabs.includes(id)) S.fTabs.push(id)" in body
    for bad in ("Date.now", "uid()", "Math.random"):
        assert bad not in body, bad
    assert "openTab(" in _fn(js, "openFile") and "openTab(" in _fn(js, "openDiff")
    assert "`diff:${" in _fn(js, "openDiff"), "a diff has its own tab id"


def test_proto_b_save_retry():
    js = _script()
    state = _fn(js, "saveStateHtml")
    for words in ("Saving", "Saved", "Not saved", "Retry"):
        assert words in state, words
    assert "aria-live" in state or 'role="status"' in state
    done = _fn(js, "finishSave")
    fail, sep, ok = done.partition("return;")
    assert sep and "'failed'" in fail, "the failed save branch ends before the success lines"
    assert "delete S.fDirty[" in ok and "delete S.fDirty[" not in fail, "a failed save keeps the dot"
    assert "S.fText[" not in done, "a failed save keeps the words"
    assert re.search(r"failOnce:\s*true", _list_literal(js, "FILE_TREE"))
    bar = _fn(js, "editorBarHtml")
    assert "saveStateHtml(" in bar and "'file-retry'" in bar
    row = _fn(js, "finishRow")
    rfail, rsep, rok = row.partition("return;")
    assert rsep and "'failed'" in rfail and "'saved'" in rok
    assert "S.setVal[" not in rfail, "a failed settings save keeps the choice on screen"
    assert re.search(r"failOnce:\s*true", _list_literal(js, "SETTINGS"))
    srow = _fn(js, "settingRowHtml")
    assert "saveStateHtml(" in srow and "'row-retry'" in srow


def test_proto_b_files_parts():
    js, md = _script(), _inventory()
    m = re.search(r"right-click \(([^)]*)\)", md)
    assert m, "the inventory names the explorer's right-click items"
    menu = _list_literal(js, "FILE_MENU")
    for word in [w.strip() for w in m.group(1).split(",")]:
        word = " ".join(word.split(" -> ")[0].split(" or ")[0].split())
        assert "'%s'" % word in menu, "the explorer menu lacks: %s" % word
    assert "addEventListener('contextmenu'" in js, "right-click opens the menu"
    assert 'data-act="ftab-close"' in _fn(js, "fileTabHtml")
    assert "S.fSplit" in _fn(js, "renderFiles") and "function toggleEditorSplit(" in js
    assert 'data-act="crumb"' in _fn(js, "crumbsHtml")
    assert re.findall(r"'([A-Za-z]+)'", _const(js, "PANEL_TABS")) == ["Terminal", "Problems", "Output"]
    scm = _fn(js, "scmHtml")
    assert 'data-act="scm-stage"' in scm and 'data-act="scm-commit"' in scm and 'id="fx-commit-msg"' in scm
    search = _fn(js, "searchHtml")
    assert 'id="fx-q"' in search and "No results for" in search
    assert "'quickopen'" in _const(js, "SHEET_VIEWS") and "function quickOpenList(" in js
    assert re.search(r"ev\.key === 'p' \|\| ev\.key === 'P'", js), "Ctrl+P opens quick open"
    assert re.findall(r"'(\w+)'", _const(js, "FILE_VIEWS")) == ["explorer", "search", "scm"]
    ids = _static_ids()
    for sid in ("fx-side", "fx-tabs", "fx-crumbs", "fx-editor", "fx-panel", "fx-phone", "sv-quickopen"):
        assert sid in ids, sid


def test_proto_b_all_settings_sections():
    inv = _settings_sections_inv(_inventory())
    assert len(inv) == 13, [n for n, _ in inv]
    js = _script()
    secs = _settings(js)
    names = [s["name"] for s in secs]
    for name, _ in inv:
        assert name in names, "settings section missing: %s" % name
    for s in secs:
        assert s["rows"], "a settings section with no rows: %s" % s["name"]
    assert "S.setSec" in _fn(js, "renderSettings") and 'data-act="set-back"' in _fn(js, "settingsPaneHtml")
    assert "settingsNavHtml(" in _fn(js, "renderSettings")


def test_proto_b_planned_badge():
    md, js = _inventory(), _script()
    secs = {s["name"]: s for s in _settings(js)}
    marks = 0
    for name, text in _settings_sections_inv(md):
        rows = secs[name]["rows"]
        for phrase in _unbuilt(text):
            marks += 1
            if re.search(r"\b(all|every row)$", phrase):
                bad = [r["label"] for r in rows if not r["planned"]]
                assert not bad, "%s is all [UNBUILT]; not badged Planned: %s" % (name, bad)
                continue
            word = phrase.split()[0].lower()
            hit = [r for r in rows if r["label"].split()[0].lower() == word]
            assert hit, "%s: no row for the [UNBUILT] item '%s'" % (name, phrase)
            bad = [r["label"] for r in hit if not r["planned"]]
            assert not bad, "%s: [UNBUILT] rows not badged Planned: %s" % (name, bad)
    assert marks >= 9, marks
    assert not [r for r in secs["Speech"]["rows"] if r["planned"]], "Speech is built today: no Planned badge"
    keys = [r for r in secs["Model & providers"]["rows"] if r["label"] == "API keys"]
    assert keys and not keys[0]["planned"]
    assert re.search(r"r\.planned \?[^:]*Planned", _fn(js, "settingRowHtml")), "the row draws the badge"
    assert "Planned" in _fn(js, "settingsNavHtml"), "a section with only planned rows says so in the nav"


def test_proto_b_settings_search_empty():
    js = _script()
    body = _fn(js, "settingsSearchHtml")
    assert "No settings match" in body and 'data-act="set-q-clear"' in body
    assert "t.id === 'set-q'" in js
    assert "settingsSearchHtml(" in _fn(js, "renderSettings")


def test_proto_b_row_reset():
    js = _script()
    body = _fn(js, "resetRow")
    assert "delete S.setVal[" in body and "toast(" in body
    assert re.search(r"isChanged\(r\)\s*\?[^:]*data-act=\"row-reset\"", _fn(js, "settingRowHtml"))
    assert "r.def" in _fn(js, "isChanged")
    assert "Reset section" in _fn(js, "settingsPaneHtml")


def test_proto_b_appearance_theme_live():
    js = _script()
    secs = {s["name"]: s for s in _settings(js)}
    theme = [r for r in secs["Appearance"]["rows"] if r["id"] == "appearance.theme"]
    assert theme and all(w in theme[0]["src"] for w in ("'dark'", "'light'", "'system'"))
    assert "apply: 'theme'" in theme[0]["src"]
    assert "setTheme(" in _fn(js, "setRow")
    assert re.findall(r"'(\w+)'", _const(js, "THEME_PREFS")) == ["dark", "light", "system"]
    assert "prefers-color-scheme: light" in _fn(js, "systemTheme")
    assert re.search(r"schemeQuery\.addEventListener\('change'", js), "System follows the viewer live"
    sets = {e["attrs"].get("data-themeset") for e in _doc() if e["tag"] == "button"}
    assert {"dark", "light", "system"} <= sets


def test_proto_b_inventory_covered():
    inv = _inventory_items(_inventory())
    page = _coverage(_script())
    have = {(r["sec"], r["item"]) for r in page}
    missing = [i for i in inv if i not in have]
    assert not missing, "inventory items with no line on the What's in here page: %s" % missing
    stale = [k for k in have if k not in set(inv)]
    assert not stale, "coverage lines the inventory no longer has: %s" % stale
    assert len(page) == len(have), "an item is listed twice"
    assert len([i for i in inv if i[0] == "gaps"]) == 20


def test_proto_b_coverage_ids_exist():
    js = _script()
    ids = _static_ids()
    set_ids = {s["id"] for s in _settings(js)}
    views = set(re.findall(r"'(\w+)'", _const(js, "FILE_VIEWS")))
    bad = []
    for r in _coverage(js):
        if r["at"] and r["at"] not in ids:
            bad.append("at %s" % r["at"])
        if r["set"] and r["set"] not in set_ids:
            bad.append("set %s" % r["set"])
        if r["view"] and r["view"] not in views:
            bad.append("view %s" % r["view"])
    assert not bad, "coverage points at things the page does not have: %s" % bad
    sec = re.search(r'<section class="screen" id="screen-coverage"[^>]*>', _page())
    assert sec and "hidden" in sec.group(0), "the What's in here page is hidden until opened"
    banner = re.search(r'<span class="banner" id="banner">(.*?)</span>\s*<span class="pbar-spacer"', _page(), re.S)
    assert banner and 'data-go="coverage"' in banner.group(1), "the banner opens it"
    assert 'data-act="cover-show"' in _fn(js, "coverageRowHtml")
    assert re.search(r"'cover-show':\s*\(t\)\s*=>\s*showCoverage\(", js), "Show goes to the screen"


def test_proto_b_later_has_reason():
    rows = _coverage(_script())
    assert rows
    for r in rows:
        if r["at"]:
            assert not r["later"], r["item"]
            continue
        assert r["later"] and r["why"], "no screen and no 'later, in <job>' with a reason: %s" % r["item"]
        assert len(r["why"].split()) >= 4, "a reason in a few words at least: %s" % r["item"]
    shown = [r for r in rows if r["at"]]
    assert len(shown) * 2 >= len(rows), "most of today's IDE is shown on a screen"


def test_proto_b2_look_fixes():
    js, css = _script(), _style()
    assert "seatCardRow(" in _fn(js, "supCards")
    row = _fn(js, "seatCardRow")
    assert 'class="seatrow' in row and 'class="sl"' in row
    assert re.search(r"\.seatrow\s*\{[^}]*grid-template-columns", css), "a steady two-line seat row"
    m = re.search(r"\.ctab\s*\{[^}]*max-width:\s*(\d+)px", css)
    assert m and int(m.group(1)) >= 280, "a tab takes the width its name needs, up to a cap"


def test_b2_checkers_catch_bad_samples():
    assert _strip_refs("Rail (selectors/nav.md:1-2) and (a, b)") == "Rail and (a, b)"
    assert _top_split("a (x; y); b") == ["a (x; y)", " b"]
    sample = "# t\n\n## 1. One\n- a; b (c; d)\n  more\n- e\n\n## Gaps against x\n1 no f; 2 no g.\n"
    assert _inventory_items(sample) == [("1", "a"), ("1", "b (c; d) more"), ("1", "e"),
                                        ("gaps", "1 no f"), ("gaps", "2 no g")]
    assert _unbuilt("rows, import [UNBUILT], auto-names [UNBUILT]") == ["import", "auto-names"]
    js = "const COVERAGE = [\n  { sec: '1', item: `a  b`, at: 'x' },\n];\n"
    assert _coverage(js) == [{"sec": "1", "item": "a b", "at": "x", "view": None, "set": None,
                              "later": None, "why": None}]


# ---------------------------------------------------------------- part c1: chat and phone chrome, seats, files

def _css_rule(css, selector):
    """The body of the first rule whose selector list holds this exact selector."""
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if selector in [s.strip() for s in sel.split(",")]:
            return body
    return None


def _px_var(css, name):
    m = re.search(r"%s:\s*(\d+)px" % re.escape(name), css)
    assert m, "the CSS variable %s is missing" % name
    return int(m.group(1))


def _rows(js, name):
    """The object rows of a list literal, one per line that opens with a brace."""
    return [ln.strip() for ln in _list_literal(js, name).splitlines() if ln.strip().startswith("{")]


def _obj_keys(js, name):
    """The top-level keys of `const NAME = { key: ..., ... };`, one key per line."""
    m = re.search(r"const %s\s*=\s*\{(.*?)\n\};" % name, js, re.S)
    assert m, "const %s = { ... }; is missing" % name
    return re.findall(r"^  '?([\w.-]+)'?:\s", m.group(1), re.M)


# -- C1 the status chip

def test_proto_c_no_floating_pill():
    text, css = _page(), _style()
    assert "live-pill" not in text and "chat-pad" not in text, "the floating pill is gone: markup, style, script"
    assert not re.search(r"position:\s*fixed", css), "nothing is pinned over the page"
    chip = [e for e in _doc() if e["attrs"].get("id") == "top-status"]
    assert chip and chip[0]["tag"] == "button" and chip[0]["attrs"].get("data-pop") == "status", \
        "the chip sits in the title row and opens the running list"
    body = _css_rule(css, ".schip")
    assert body is not None and "position" not in body, "the chip is in the row, never floating"


def test_proto_c_chip_idle():
    js = _script()
    chip = _fn(js, "statusChipHtml")
    assert "runningSeats()" in chip and "Idle" in chip and "st-idle" in chip
    assert "Nothing is running" in _fn(js, "statusListHtml"), "the list says nothing runs"
    run = _fn(js, "runningSeats")
    assert "seatList()" in run and "RUNNING_ST.includes(" in run
    assert re.search(r"const RUNNING_ST\s*=\s*\['working',\s*'checking',\s*'needs'\]", js)


def test_proto_c_chip_many():
    js, css = _script(), _style()
    rows = _rows(js, "BIG_SEATS")
    assert len([r for r in rows if "st: 'working'" in r]) == 9, "the big sample has 9 running seats"
    seats = _fn(js, "seatList")
    assert "S.sample === 'big'" in seats and "BIG_SEATS" in seats
    assert "} working" in _fn(js, "statusChipHtml"), "the chip counts: 9 working"
    body = _css_rule(css, ".slist")
    assert body and "overflow-y: auto" in body and "max-height" in body, "the list scrolls"


def test_proto_c_chip_updates():
    js = _script()
    seats = _fn(js, "seatList")
    assert "rkDone ? 'waiting'" in seats, "a finished worker is waiting, so it leaves the running list"
    assert "run.tick" in seats, "a running seat's time grows during Play"
    assert "render();" in _fn(js, "onTick")
    r = _fn(js, "render")
    assert "renderChrome()" in r and "renderPop()" in r and "renderSheet()" in r, "an open list re-draws each tick"
    assert "statusChipHtml(" in _fn(js, "renderChrome")


def test_proto_c_chip_one_source():
    js = _script()
    # part e3: the second chat is a pane now; its head carries the chip
    assert "statusChipHtml(" in _fn(js, "renderChrome") and "statusChipHtml(" in _fn(js, "paneChatHeadHtml"), \
        "both open chats show the chip"
    for name in ("statusChipHtml", "statusListHtml"):
        body = _fn(js, name)
        assert "runningSeats()" in body and "seatList()" not in body, "%s reads the one list" % name
    assert "status:" in _const(js, "POP_TITLES") and "statusListHtml(" in _fn(js, "popHtml")


def test_proto_c_chip_needs_you():
    js = _script()
    chip = _fn(js, "statusChipHtml")
    assert "needs you" in chip and "I.needs" in chip and "st-needs" in chip, "colour, icon and word"
    assert "statusBadge(" in _fn(js, "statusListHtml"), "every row says its state in icon and word"
    assert "'needs'" in _fn(js, "ccSeatState"), "a seat can wait on the person"


# -- C2 the API seat and the seat sheet

def test_proto_c_gemini_seat():
    js = _script()
    seats = _fn(js, "seatList")
    assert "name: 'Gemini'" in seats and "be: 'api'" in seats
    assert "API \u2014 " in _fn(js, "beLabel")
    assert "['google', 'Google']" in _const(js, "SEAT_PROVIDERS")
    assert "'seat'" in _const(js, "SHEET_VIEWS") and "sv-seat" in _static_ids()
    for name in ("seatCardRow", "seatRow", "switcherHtml", "statusListHtml"):
        assert "seat-open" in _fn(js, name), "%s opens the seat's settings" % name
    sheet = _fn(js, "seatSheetHtml")
    for words in ("Identity", "Model", "Behaviour", "Key", "Test seat"):
        assert words in sheet, words
    roles = _const(js, "SEAT_ROLES")
    for role in ("Worker", "Reviewer", "Supervisor", "Merge"):
        assert "'%s'" % role in roles, role
    ident = _fn(js, "seatIdentityHtml")
    assert "SEAT_ROLES" in ident and "SEAT_COLOURS" in ident
    assert "inside Claude Code" in _fn(js, "seatCcHtml"), "a Claude Code seat shows its own rows"
    assert "seatCcHtml(" in sheet


def test_proto_c_seat_no_key():
    js = _script()
    assert re.search(r"xai:\s*null", _const(js, "SEAT_KEYS")), "a provider with no saved key"
    assert "No key \u2014 add one" in _fn(js, "seatKeyHtml")
    t = _fn(js, "seatTestHtml")
    assert 'aria-disabled="true"' in t and "Add a key first" in t, "Test is off and says why"


def test_proto_c_seat_long_prompt():
    js, css = _script(), _style()
    body = _css_rule(css, ".sprompt")
    assert body and "-webkit-line-clamp: 3" in body, "a three-line preview"
    beh = _fn(js, "seatBehaviourHtml")
    assert 'class="sprompt"' in beh and ">Edit<" in beh
    m = re.search(r"prompt:\s*'((?:[^'\\]|\\.)*)'", _const(js, "SEAT_SEED"))
    assert m and len(m.group(1)) > 300, "the sample prompt is long enough to fold"


def test_proto_c_seat_unknown_model():
    js = _script()
    profs = set(_obj_keys(js, "SEAT_PROFILES"))
    # part d3: the seat sheet lists the same MODELS as the chat picker (SEAT_MODELS is gone)
    models = set(_literal_model_ids(js))
    assert profs and models - profs, "a model with no profile gets the safe floor"
    assert "|| SEAT_FLOOR" in _fn(js, "seatProfile")
    floor = _const(js, "SEAT_FLOOR")
    assert "floor: true" in floor and "thinking: false" in floor
    rows = _fn(js, "seatModelRows")
    line = [ln for ln in rows.splitlines() if "if (p.floor)" in ln]
    assert line, "the floor has its own branch"
    assert "seatTempHtml(" in line[0] and "seatReplyHtml(" in line[0]
    for other in ("seatEffortHtml(", "seatThinkHtml(", "seatTopPHtml(", "seatStopsHtml("):
        assert other not in line[0] and other in rows, other


def test_proto_c_seat_temp_range():
    js = _script()
    c = _fn(js, "clampTemp")
    assert "Math.min(" in c and "Math.max(" in c and "goes from" in c, "clamped and said"
    assert "clampTemp(" in _fn(js, "setSeatTemp") and "clampTemp(" in _fn(js, "setSeatModel"), \
        "typing a number and changing the model both clamp"
    prof = _const(js, "SEAT_PROFILES")
    assert re.search(r"temp:\s*\[0,\s*2\]", prof) and re.search(r"temp:\s*\[0,\s*1\]", prof)


def test_proto_c_seat_discard():
    js = _script()
    d = _fn(js, "discardSeat")
    assert "S.seatDraft = clone(seatSavedCfg(" in d
    assert "S.seatSaved[" not in d, "discard never writes the saved copy"
    s = _fn(js, "saveSeat")
    assert "S.seatSaved[" in s and "announce(" in s
    assert "Saved" in _fn(js, "seatFootHtml")


def test_proto_c_seat_unsaved_confirm():
    js = _script()
    close = _fn(js, "closeSheet")
    assert "seatGuard()" in close and "return false" in close
    assert "seatGuard()" in _fn(js, "openSheet"), "switching the sheet away asks too"
    g = _fn(js, "seatGuard")
    assert "seatDirty()" in g and "if (!S.seatAsk)" in g, "asked once"
    ask = _fn(js, "seatAskHtml")
    assert "Keep editing" in ask and "Discard" in ask
    click = re.search(r"if \(d\.go\) \{(.*?)\n  \}", js, re.S)
    assert click and "closeSheet(false) === false" in click.group(1), "leaving by a link asks too"


def test_proto_c_seat_test_fails():
    js = _script()
    assert re.search(r"google:\s*\{[^}]*failOnce:\s*true", _const(js, "SEAT_KEYS"))
    t = _fn(js, "runSeatTest")
    fail, sep, ok = t.partition("return;")
    assert sep and "'failed'" in fail and "did not answer" in fail
    assert "'ok'" in ok
    assert "Retry" in _fn(js, "seatTestHtml")


def test_proto_c_seat_key_masked():
    js = _script()
    keys = _const(js, "SEAT_KEYS")
    assert not re.search(r"sk-|AIza|xai-", keys), "no key text is kept in the page"
    lasts = re.findall(r"last4:\s*'([^']*)'", keys)
    assert lasts and all(len(x) == 4 for x in lasts)
    k = _fn(js, "seatKeyHtml")
    assert "maskKey(" in k and "<input" not in k, "a key is only ever shown masked"
    assert "last4" in _fn(js, "maskKey")


def test_proto_c_seat_thinking_by_profile():
    js = _script()
    rows = _fn(js, "seatModelRows")
    assert "p.thinking ?" in rows and "p.efforts.length ?" in rows
    prof = _const(js, "SEAT_PROFILES")
    assert "thinking: true" in prof and "thinking: false" in prof
    for bad in ("'gemini", "'gpt", "'grok", "'opus", "'sonnet"):
        assert bad not in rows, "rows come from the profile, never a model list"


# -- C3 the phone header

def test_proto_c_header_height():
    css = _style()
    head, bar = _px_var(css, "--phone-head-h"), _px_var(css, "--pbar-h-phone")
    assert head + bar <= 96, "header %d + demo bar %d at 390 px" % (head, bar)
    assert head >= 44 and bar >= 44, "both still hold a 44 px touch target"
    ph = _css_rule(css, '.frame[data-form="phone"]')
    assert ph and "var(--phone-head-h)" in ph
    edge = _css_rule(css, '.frame[data-form="phone"].edge')
    assert edge and "var(--phone-head-h)" in edge
    small = re.search(r"@media \(max-width: 700px\) \{\s*\.pbar \{ flex-wrap: nowrap;([^}]*)\}", css)
    assert small and "height: var(--pbar-h-phone)" in small.group(1), "the bar is one row of that height"
    assert re.search(r"\.pw \{[^}]*clip", css), "the demo controls show as icons, words kept for readers"


def test_proto_c_header_no_chip():
    js = _script()
    chrome = _fn(js, "renderChrome")
    assert "inLoop(cur)" in chrome and "loopChip(cur)" in chrome
    assert "c.loop" in _fn(js, "inLoop")
    assert "c && c.loop ?" in _fn(js, "loopChip"), "no loop, no chip: the title takes the room"
    assert any("loop:" not in r for r in _rows(js, "YOUR_CHATS")), "a sample chat with no loop"


def test_proto_c_header_long_title():
    js, css = _script(), _style()
    chrome = _fn(js, "renderChrome")
    assert 'class="title-btn"' in chrome and 'title="${esc(title)}"' in chrome
    body = _css_rule(css, ".title-btn > span")
    assert body and "text-overflow: ellipsis" in body and "min-width: 0" in body
    assert "esc(c.title)" in _fn(js, "switchRow"), "the switcher shows the whole title"
    mt = _css_rule(css, "#sv-menu .mrow .mt b")
    assert mt and "white-space: normal" in mt, "the switcher wraps a long title"


def test_proto_c_header_all_reachable():
    js = _script()
    els = _doc()
    more = [e for e in els if e["attrs"].get("id") == "top-more"]
    assert more and more[0]["attrs"].get("data-pop") == "more" and "phone-only" in more[0]["attrs"].get("class", "")
    sw = [e for e in els if e["attrs"].get("id") == "loop-switch"][0]
    assert "desk-only" in sw["attrs"].get("class", ""), "on the phone the switch lives in More"
    body = _fn(js, "moreHtml")
    for need in ('data-act="loop-switch"', 'role="switch"', 'data-sheet="inbox"', 'data-sheet="details"',
                 "chatMenuItems(", 'data-act="palette"', 'data-go="coverage"', 'data-pop="status"'):
        assert need in body, need
    assert "moreHtml(" in _fn(js, "popHtml") and "more:" in _const(js, "POP_TITLES")
    chrome = _fn(js, "renderChrome")
    assert "#top-inbox" in chrome and "phoneChat" in chrome, "the bell leaves the header only where More holds it"


# -- C4 files on the phone

def test_proto_c_phone_editor():
    js, css = _script(), _style()
    body = _fn(js, "editorBodyHtml").strip()
    assert body.startswith("if (S.form === 'phone') return phoneEditorHtml("), "the phone gets the editor"
    ed = _fn(js, "phoneEditorHtml")
    assert "fileEditorHtml(" in ed, "the same editing box as the desktop"
    bar = _fn(js, "phoneEditorBarHtml")
    assert "S.fDirty[" in bar and "mdot" in bar and 'data-act="file-save"' in bar
    assert "PHONE_KEYS" in _fn(js, "keyBarHtml") and "keyBarHtml(" in ed
    keys = _const(js, "PHONE_KEYS")
    for k in ("Tab", "(", "[", "{", "Undo", "Redo"):
        assert "'%s'" % k in keys, k
    assert "\u2190" in keys and "\u2192" in keys, "the arrows"
    assert not re.search(r'\[data-form="phone"\] \.code-edit\s*\{[^}]*display:\s*none', css), "the box shows on the phone"
    assert "phoneFilesHtml(" in _fn(js, "renderFiles")
    assert "phoneEditorHtml(" in _fn(js, "phoneFilesHtml")
    assert 'class="hk"' in _fn(js, "hlHtml"), "syntax colour"
    assert "hlHtml(" in _fn(js, "fileEditorHtml")
    assert "editorKey(" in js.replace(_fn(js, "editorKey"), ""), "the key bar reaches its handler"


def test_proto_c_editor_none_open():
    js = _script()
    body = _fn(js, "phoneFilesHtml")
    assert body.strip().startswith("if (S.fPhoneFile)"), "the editor only for an open file; else the tree"
    opened, sep, tree = body.partition("\n  }\n")
    assert sep and "phoneEditorHtml(" in opened and "phoneEditorHtml(" not in tree, "no file open: no editor"
    assert "fxp-row" in tree and "This folder is empty" in tree


def test_proto_c_editor_binary():
    js = _script()
    ed = _fn(js, "phoneEditorHtml")
    assert "cantEditHtml(" in ed and "f.kind === 'binary'" in ed
    c = _fn(js, "cantEditHtml")
    assert "Can't edit this file" in c and "binary" in c


def test_proto_c_editor_big_file():
    js = _script()
    ed = _fn(js, "phoneEditorHtml")
    assert "f.kind === 'big'" in ed and "S.fBigOk[" in ed, "a big file asks once, then opens in the editor"
    assert "fileEditorHtml(" in ed, "line numbers come with the editor"
    bar = _fn(js, "phoneEditorBarHtml")
    assert "Go to line" in bar and 'data-act="goto-open"' in bar
    assert "goLine(" in _fn(js, "gotoLine")
    assert "BIG_FILE_LINES" in _fn(js, "fileText")
    assert re.search(r"if \(text\.length > HL_MAX\) return null;", _fn(js, "hlHtml")), \
        "past the cap the colour copy is skipped, so typing in a big file stays quick"
    assert "html === null" in _fn(js, "paintEditors"), "the editor falls back to plain text"


def test_proto_c_move_into_self():
    js = _script()
    m = _fn(js, "moveRefusal")
    assert "under(dir, [p])" in m and "inside itself" in m, "a folder never goes into its own child"
    assert "is already in" in m, "nor where the name is taken"
    assert "moveRefusal(" in _fn(js, "moveTo") and "moveRefusal(" in _fn(js, "moveSheetHtml"), \
        "refused in the picker with why, and again on the move"
    assert "'move'" in _const(js, "SHEET_VIEWS") and "sv-move" in _static_ids()


def test_proto_c_rename_rules():
    js = _script()
    n = _fn(js, "nameError")
    assert "\\\\/" in n, "a slash is refused"
    assert "is already in this folder" in n
    assert "nameInputHtml(" in _fn(js, "phoneFilesHtml"), "the phone renames in place, same rules, reason shown"


def test_proto_c_delete_undo():
    js = _script()
    assert "k === 'delete') askDelete(" in _fn(js, "fileAction"), "delete asks in the page first"
    ask = _fn(js, "askDelHtml")
    assert "del-yes" in ask and "del-no" in ask and "Undo" in ask
    assert "restoreDeleted(snap)" in _fn(js, "deleteFiles")
    r = _fn(js, "restoreDeleted")
    assert "S.files.push(" in r and "S.fDisk[" in r, "undo puts it back in place, words and all"
    assert "askDelHtml(" in _fn(js, "phoneFilesHtml") and "askDelHtml(" in _fn(js, "explorerHtml")


def test_proto_c_live_edit_conflict():
    js = _script()
    step = _fn(js, "liveEditStep")
    keep, sep, write = step.partition("return;")
    assert sep and "S.fDirty[" in keep and "S.fConflict[" in keep, "unsaved edits get the bar"
    assert "S.fText[" not in step, "a worker never writes over the person's words"
    assert "S.fDisk[" in write, "with no edits, the lines update live"
    assert "liveEditStep()" in _fn(js, "onTick") and "liveEditReset()" in _fn(js, "resetRun")
    bar = _fn(js, "conflictHtml")
    for words in ("Changed by", "Reload", "Keep mine", "Compare"):
        assert words in bar, words
    assert "is editing" in _fn(js, "liveBadgeHtml")
    assert "conflictHtml(" in _fn(js, "phoneEditorHtml") and "conflictHtml(" in _fn(js, "renderFiles")


def test_proto_c_editor_save_retry():
    js = _script()
    bar = _fn(js, "phoneEditorBarHtml")
    assert "saveStateHtml(" in bar and "'file-retry'" in bar
    assert "S.fText[" not in _fn(js, "finishSave"), "a failed save keeps the edit"


def test_proto_c_chat_file_link():
    js = _script()
    link = _fn(js, "fileLinks")
    assert "open-file-link" in link and "S.files" in link
    assert "fileLinks(" in _fn(js, "streamHtml"), "every chat's words pass through it"
    for name in ("supTurn", "pTurnHtml"):
        assert "streamHtml(" in _fn(js, name), name
    act = re.search(r"'open-file-link':\s*\(t\)\s*=>\s*(.*?)\n", js)
    assert act and "openFileLink(" in act.group(1)
    o = _fn(js, "openFileLink")
    assert "openFile(" in o and "gone" in o, "a file that moved says so"
    assert ".py" in "".join(_rows(js, "SUP_BASE")), "a sample message names a file"


def test_proto_c_file_actions_all():
    js = _script()
    labels = [x.lower() for x in re.findall(r"\['[\w-]+',\s*'([^']+)'", _list_literal(js, "FILE_MENU"))]
    for want in ("new file", "new folder", "rename", "move...", "copy", "duplicate", "delete",
                 "copy path", "add to chat"):
        assert want in labels, want
    fa = _fn(js, "fileAction")
    assert "k === 'move'" in fa and "k === 'dup'" in fa
    lp = _fn(js, "startLongPress")
    assert "openFileMenu(" in lp and "setTimeout(" in lp, "a long press opens the actions"
    assert "startLongPress(" in js.replace(lp, ""), "rows reach it"
    assert 'data-act="tree-menu"' in _fn(js, "phoneFilesHtml"), "a visible way in, for keys and readers"


def test_proto_c_owed_words():
    text, js = _page(), _script()
    hint = re.search(r'<p class="hint">(.*?)</p>', text, re.S)
    assert hint and "floating pill" not in hint.group(1)
    head = re.search(r"<!-- livework-proto (.*?)-->", text, re.S)
    assert head
    for part in ("a,", "b1", "b2", "c1"):
        assert part in head.group(1), part
    lines = [ln for ln in _list_literal(js, "COVERAGE").splitlines() if "at: 'fx-phone'" in ln]
    assert lines and not any("read-only" in ln for ln in lines), "the coverage note says the phone edits"


def test_proto_c_hunted_cases():
    """Cases found while building c1, beyond the class-probed list."""
    js = _script()
    # a seat name that is empty or already taken is refused before it is saved
    err = _fn(js, "seatNameError")
    assert "if (!name) return" in err and "s.id !== S.seatOpen" in err and "toLowerCase()" in err
    assert re.search(r"const err = seatNameError\(d\);\s*if \(err\) \{[^}]*return; \}", _fn(js, "saveSeat"))
    # the phone key bar types into the phone editor, never the hidden desktop copy of the same file
    assert "closest(S.form === 'phone' ? '#fx-phone' : '#fx-editor')" in _fn(js, "editorFor")
    for name in ("editorKey", "stepHist", "goLine"):
        assert "editorFor(" in _fn(js, name), name
    # the lift that ends a long press neither opens the row nor shuts the menu it opened
    assert re.search(r"LP\.swallowUntil = Date\.now\(\) \+ LONG_PRESS_LIFT_MS", js)
    assert re.search(r"if \(swallow\) \{ ev\.preventDefault\(\); ev\.stopImmediatePropagation\(\); \}", js)
    # a seat removed while its sheet is open says so instead of showing stale settings
    assert "dataset.gone" in _fn(js, "renderSheet")


def test_c_checkers_catch_bad_samples():
    css = ".a, .b { color: red; }\n.c { x: 1; }"
    assert _css_rule(css, ".b") == " color: red; " and _css_rule(css, ".d") is None
    assert _px_var(":root { --h: 52px; }", "--h") == 52
    js = "const L = [\n  { a: 1 },\n  // x\n  { b: 2 },\n];\nconst O = {\n  one: 1,\n  'two.x': { y: 2 },\n};\n"
    assert _rows(js, "L") == ["{ a: 1 },", "{ b: 2 },"]
    assert _obj_keys(js, "O") == ["one", "two.x"]


# ---------------------------------------------------------------- part c2: the loop views

def _obj_row(js, name, key):
    """The one line of `const NAME = { ... };` that holds this key."""
    m = re.search(r"const %s\s*=\s*\{(.*?)\n\};" % name, js, re.S)
    assert m, "const %s = { ... }; is missing" % name
    for ln in m.group(1).splitlines():
        if re.match(r"\s*'?%s'?:\s" % re.escape(key), ln):
            return ln
    raise AssertionError("%s has no row %s" % (name, key))


def _act(js, name):
    """The one-line body of an act table entry: `name: (t) => ...`."""
    m = re.search(r"^\s*'?%s'?:\s*\([^)]*\)\s*=>\s*(.*)$" % re.escape(name), js, re.M)
    assert m, "the act %s is missing" % name
    return m.group(1)


# -- C5 the timeline

def test_proto_c_timeline_empty():
    tl = _fn(_script(), "timelineHtml")
    m = re.search(r"if \(!list\.length\) return emptyState\((.*?)\);", tl)
    assert m, "no jobs: an empty state, never an empty grid"
    words = m.group(1)
    assert "No jobs on the timeline yet" in words
    for what in ("started", "how long", "cost", "tries"):
        assert what in words, "the empty state says what will show: %s" % what


def test_proto_c_timeline_no_cost():
    js = _script()
    assert re.search(r"usd:\s*null", _const(js, "RUNS")), "a sample job whose cost was never recorded"
    c = _fn(js, "costText")
    assert "cost not recorded" in c
    assert c.index("=== null") < c.index("toFixed("), "a missing cost is said, never shown as $0.00"
    assert "costText(" in _fn(js, "jobDetailHtml") and "costShort(" in _fn(js, "boardCard")
    assert "costText(" in _fn(js, "costShort")


def test_proto_c_timeline_many():
    js, css = _script(), _style()
    assert re.search(r"const HUGE_PLAN_SIZE\s*=\s*60\b", js)
    j = _fn(js, "jobs")
    assert "S.sample === 'huge'" in j and "HUGE_PLAN_SIZE" in j
    samples = {e["attrs"].get("data-sample") for e in _doc() if e["tag"] == "button"}
    assert "huge" in samples, "the demo bar offers the 60-job sample"
    # part d2: the chart replaced the compact rows; one detail open at a time (S.tlPick), steady chart rows
    assert re.search(r"tlPick:\s*null", _const(js, "S")), "one open detail at a time"
    row = _css_rule(css, ".tlc-row")
    assert row and "height: var(--tl-row)" in row, "every row the same compact height"
    ln = _css_rule(css, ".tlc-nm")
    assert ln and "text-overflow: ellipsis" in ln and "white-space: nowrap" in ln, "one line per name"


def test_proto_c_timeline_keeps_open():
    js = _script()
    # part d2: the open detail is the chart's picked job (S.tlPick), not an open row
    assert re.search(r"tlPick:\s*null", _const(js, "S")), "the open detail lives in the page state"
    assert "tlPick" not in _act(js, "planview"), "switching views never closes the open detail"
    assert "S.tlPick" in _fn(js, "timelineHtml"), "the timeline draws the detail that was open"
    assert "tlPick" not in _fn(js, "renderPlan")


def test_proto_c_timeline_tries():
    js = _script()
    row = _obj_row(js, "RUNS", "pageready-c")
    assert len(re.findall(r"\bst: '", row)) == 3, "a sample job with three tries"
    assert "'failed'" in row and "'done'" in row
    d = _fn(js, "jobDetailHtml")
    assert "r.tries.map(" in d and "Try ${" in d, "each try is its own sub-row"
    tries = d[d.index("r.tries.map("):]
    assert "statusBadge(" in tries and ".note" in tries, "each try says its result"


def test_proto_c_timeline_detail_fields():
    js = _script()
    d = _fn(js, "jobDetailHtml")
    for label in ("Started", "Finished", "Took", "Cost", "Tries", "Seat and model"):
        assert ">%s<" % label in d, label
    for call in ("dayTime(", "durationText(", "costText(", "r.seat", "j.model"):
        assert call in d, call
    assert 'data-go="job"' in d and 'data-go="changes"' in d, "links to its chat and its changes"
    assert "jobDetailHtml(" in _fn(js, "tlPanelHtml"), "a bar opens the detail (part d2: the panel, or the sheet)"


# -- C6 the board

def test_proto_c_board_empty_column():
    js = _script()
    rows = _rows(js, "BOARD_COLS")
    assert len(rows) == 5
    for r in rows:
        assert re.search(r"empty: '[^']{20,}'", r), "an empty column says what lands there: %s" % r
    b = _fn(js, "boardHtml")
    assert "c.empty" in b and "None match" in b, "empty, and empty because of a filter, say different things"


def test_proto_c_board_many():
    js, css = _script(), _style()
    body = _css_rule(css, ".bcol-body")
    assert body and "overflow-y: auto" in body and "max-height" in body, "each column scrolls on its own"
    assert "g.length" in _fn(js, "boardHtml"), "each column says its count"
    assert "hugeExtras(" in _fn(js, "jobs")


def test_proto_c_board_no_hand_merge():
    js = _script()
    r = _fn(js, "boardRefusal")
    assert "col === 'merged'" in r and "Only the loop merges" in r
    assert "merged" not in _obj_keys(js, "MOVE_TO"), "Merged is never a hand move"
    m = _fn(js, "moveCard")
    assert "boardRefusal(" in m and m.index("boardRefusal(") < m.index("S.moved["), "refused before it moves"
    assert "if (why)" in m
    menu = _fn(js, "boardMoveHtml")
    assert "boardRefusal(" in menu and 'aria-disabled="true"' in menu, "the menu shows why Merged is off"
    assert "moveCard(" in _fn(js, "boardDrop"), "a drop takes the same path as the menu"


def test_proto_c_board_move_menu():
    js = _script()
    card = _fn(js, "boardCard")
    assert 'data-act="move-open"' in card and "to...\"" in card, "every card has Move to..."
    assert "openPop('boardmove'" in _act(js, "move-open")
    assert "boardmove:" in _const(js, "POP_TITLES")
    assert "boardMoveHtml(" in _fn(js, "popHtml")
    assert "draggable=" in card, "a desktop card drags"
    for ev in ("dragstart", "dragover", "drop", "dragend"):
        assert "addEventListener('%s'" % ev in js, ev
    assert "openSheet('jobinfo'" in _act(js, "job-info"), "a card opens the same detail as the timeline row"
    assert "'jobinfo'" in _const(js, "SHEET_VIEWS") and "sv-jobinfo" in _static_ids()
    assert "jobDetailHtml(" in _fn(js, "renderSheet")


def test_proto_c_board_state_words():
    js = _script()
    words = [re.search(r"word: '([^']+)'", r).group(1) for r in _rows(js, "BOARD_COLS")]
    assert words == ["Queued", "Running", "Waiting on you", "Reviewing", "Merged"]
    for r in _rows(js, "BOARD_COLS"):
        assert re.search(r"icon: '(\w+)'", r), "each column has its icon"
    assert "statusBadge(" in _fn(js, "boardCard"), "a card says its state in icon and word"
    head = _fn(js, "boardHtml")
    assert "I[c.icon]" in head and "c.word" in head and "st-${c.icon}" in head, "colour + icon + word"
    f = _fn(js, "boardFilterHtml")
    assert "Seat" in f and "State" in f, "the filter row: seat and state"


# -- C7 the list, shaped like the real game plan page

def test_proto_c_list_not_started():
    js = _script()
    p = _fn(js, "jobParts")
    assert "if (!r.start) return []" in p, "no start, no parts"
    row = _fn(js, "listRow")
    assert "parts.length" in row and "not started" in row


def test_proto_c_list_like_page():
    js = _script()
    page = _fn(js, "listHtml")
    for words in ("jobs done", "Last updated", "Estimated finish", "in progress now", "spent", "The jobs"):
        assert words in page, words
    assert "listRow(" in page and "LIST_FIRST" in page, "running and waiting jobs first"
    assert 'data-act="list-done"' in page and "aria-expanded" in page, "Done jobs fold away"
    row = _fn(js, "listRow")
    for part in ("class=\"num\"", "jobParts(", "class=\"meter\"", "costShort(", "etaText("):
        assert part in row, part
    first = _const(js, "LIST_FIRST")
    for st in ("needs", "failed", "working", "checking", "waiting"):
        assert "'%s'" % st in first, st
    assert "'done'" not in first


# -- C8 the polish pass, and the owed words

def test_proto_c_loop_polish():
    css = _style()
    m = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n\}", css, re.S)
    assert m
    # part d2: the chart's panel replaced the open row (.tl-detail) and its chevron; the bar is the phone target
    for cls in (".tlc-panel", ".bcard", ".gp-fold .chev"):
        assert cls in m.group(1), "reduced motion covers %s" % cls
    tap = re.findall(r'\.frame\[data-form="phone"\] ([^{]+)\{[^}]*min-height: var\(--tap\)', css)
    joined = " ".join(tap)
    for cls in (".tlc-bar", ".bc-move", ".bf-sel select", ".gpj-t"):
        assert cls in joined, "a 44 px phone target: %s" % cls
    assert re.search(r"\.bcol\[data-drop=\"no\"\]", css), "a refused drop looks refused"
    # the loading state: picking a sample reads the plan for a moment, the rows keep their height, the pulse stops on reduced motion
    js = _script()
    assert "S.planLoading" in _fn(js, "renderPlan"), "the plan views draw a loading state"
    pl = _fn(js, "planLoad")
    assert "S.planLoading = true" in pl and "S.planLoading = false" in pl
    assert re.search(r"d\.sample && t\.closest\('\.pbar'\)\) \{ planLoad\(\); setSample", js), "a demo-bar sample pick loads"
    lh = _fn(js, "planLoadingHtml")
    assert 'role="status"' in lh and 'aria-busy="true"' in lh and "Reading the game plan" in lh
    assert "min-height: var(--tl-row)" in (_css_rule(css, ".skel-row") or ""),"a loading row keeps the row height"
    assert ".skel-row i" in m.group(1), "reduced motion stops the loading pulse"


def test_proto_c2_owed_words():
    text = _page()
    head = re.search(r"<!-- livework-proto (.*?)-->", text, re.S)
    assert head and "c2" in head.group(1) and "a, b1, b2, c1" in head.group(1)
    hint = re.search(r'<p class="hint">(.*?)</p>', text, re.S)
    assert hint and "Timeline" in hint.group(1) and "Move to" in hint.group(1)


def test_c2_checkers_catch_bad_samples():
    js = "const R = {\n  a: { x: 1 },\n  'b-c': { y: 2 },\n};\nconst ACTS = {\n  go: (t) => run(t),\n};\n"
    assert _obj_row(js, "R", "b-c").strip() == "'b-c': { y: 2 },"
    assert _act(js, "go") == "run(t),"
    try:
        _obj_row(js, "R", "z")
    except AssertionError:
        pass
    else:
        raise AssertionError("_obj_row found a row that is not there")


def test_proto_c2_hunted_cases():
    """Cases found while building c2, beyond the class-probed list."""
    js = _script()
    # two top-level functions with one name: the later silently replaces the earlier (c2's board move once broke c1's file move)
    names = re.findall(r"^(?:async )?function (\w+)\(", js, re.M) + re.findall(r"^const (\w+)\s*=", js, re.M)
    dups = sorted({x for x in names if names.count(x) > 1})
    assert dups == [], "names defined twice: %s" % dups
    # every demo sample has its plan words and its finish estimate (a missing one crashed the plan screen)
    samples = {e["attrs"].get("data-sample") for e in _doc() if e["tag"] == "button"} - {None}
    assert samples <= set(_obj_keys(js, "PLAN_META")), samples
    eta = set(re.findall(r"(\w+):\s*'", _const(js, "PLAN_ETA")))
    assert samples <= eta, samples - eta
    # a Play tick during a drag never pulls the card out from under the pointer
    assert "S.dragJob && planView() === 'board'" in _fn(js, "renderPlan")
    # a refused drop says why, once, when the drag ends
    assert re.search(r"addEventListener\('dragend'[^\n]*\n(?:[^\n]*\n){0,3}\s*const why = S\.dragJob \? S\.dragWhy : ''", js)
    # a new sample clears the hand moves and the filters; Reset takes back reviewkeep's move
    ss = _fn(js, "setSample")
    assert "S.moved = {}" in ss and "S.boardSeat = ''" in ss and "S.boardSt = ''" in ss
    assert "delete S.moved.reviewkeep" in _fn(js, "resetRun")
    # a held reviewkeep answers like any other job, not through Play's own question
    assert "id === 'reviewkeep' && !j.moved" in _fn(js, "answer")
    # a seat filter whose seat left never hides every card behind a choice nobody can see
    assert "!seats.includes(S.boardSeat)" in _fn(js, "boardFilterHtml")
    # a job that merged since its hand move leaves the move behind
    assert "j.status === 'done') return j" in _fn(js, "withMove")
    # moving a job you stopped really moves it, and Undo restores the stop and the answer
    mc = _fn(js, "moveCard")
    assert "delete S.stopped[id]" in mc and "before.stopped" in mc and "before.answer" in mc


# ---------------------------------------------------------------- part d1: the phone chat and the model picker
# Plan: Part d, sheet livework-proto-d1 (D1-D7) and the part d Inputs table rows for d1. D1-D5 change the phone
# form only; D6 (the picker) and D7 (the seat sheet from the chat) apply where the plan says.

D1_PHONE_START = "/* ===== part d1: the phone chat (390 px only) */"
D1_PHONE_END = "/* ===== end part d1: the phone chat */"
NEEDS_TEXT_ACTS = ("send-sup", "p-send", "send-job", "steer", "queue", "p-steer", "p-queue")


def _d1_phone_css(css=None):
    css = _style() if css is None else css
    a, b = css.find(D1_PHONE_START), css.find(D1_PHONE_END)
    assert 0 <= a < b, "the part d1 phone block is missing"
    return css[a + len(D1_PHONE_START):b]


def _unscoped_selectors(block):
    """Selectors in a CSS block that are not scoped to the phone form."""
    bad = []
    for sel, _body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", block, flags=re.S)):
        for s in sel.split(","):
            s = s.strip()
            if s and not s.startswith('.frame[data-form="phone"]'):
                bad.append(s)
    return bad


def _profile(js, model):
    m = re.search(r"'%s':\s*\{([^}]*)\}" % re.escape(model), _const(js, "PROFILES"))
    assert m, "the chat picker has no profile for %s" % model
    return m.group(1)


def _seat_profile(js, model):
    m = re.search(r"'%s':\s*\{([^}]*)\}" % re.escape(model), _const(js, "SEAT_PROFILES"))
    return m.group(1) if m else None


def _model_rows(js):
    return _rows(js, "MODELS")


# -- the phone chat (D1-D5)

def test_proto_d_chat_empty():
    js = _script()
    body = _fn(js, "renderPchat")
    assert "chatEmptyHtml(" in body, "a chat with no messages shows its own empty state"
    assert "composer').hidden = true" not in body, "the composer stays for the first message"
    empty = _fn(js, "chatEmptyHtml")
    assert "emptyState(" in empty
    words = re.findall(r"'([^']{10,})'|`([^`]{10,})`", empty)
    assert words and all(len(a or b) <= 120 for a, b in words), "short words on a phone"
    assert "chipText(" in empty, "it says which model answers"


def test_proto_d_tools_many():
    js, css = _script(), _style()
    assert re.search(r"const MANY_STEPS\s*=\s*40;", js), "a sample reply with 40 tool steps"
    assert "MANY_STEPS" in _fn(js, "manySteps")
    assert "tools: manySteps()" in _const(js, "P_SEED"), "the 40 steps ride on a real reply"
    fold = _fn(js, "toolFoldHtml")
    assert "toolSummary(" in fold and "open ?" in fold, "one line; the list only when open"
    assert 'aria-expanded="${open}"' in fold
    lst = _css_rule(css, ".tf-list")
    assert lst and "max-height" in lst and "overflow-y: auto" in lst, "40 rows scroll inside the fold"
    assert "toolFoldHtml(" in _fn(js, "pTurnHtml")


def test_proto_d_tool_failed():
    js = _script()
    assert "failed: true" in _list_literal(js, "LOGIN_STEPS"), "a sample step that failed"
    assert ".failed" in _fn(js, "toolSummary")
    fold = _fn(js, "toolFoldHtml")
    assert "st-failed" in fold and "STATUS.failed.icon" in fold and "failed</span>" in fold, \
        "a failed step: colour, icon and word on the folded line"
    assert "st-failed" in _fn(js, "toolStepHtml"), "and on its own row when open"


def test_proto_d_header_one_row():
    js, css = _script(), _style()
    chrome = _fn(js, "renderChrome")
    assert "phoneChatHeadHtml(" in chrome
    head = _fn(js, "phoneChatHeadHtml")
    assert 'class="tt"' in head and 'class="tp"' in head and "S.folder" in head, "the title over the project"
    assert "chatWorking(" in chrome and "#top-spin" in chrome, "a spinner while a seat in this chat works"
    assert "chip.hidden = phoneChat ||" in chrome, "the status chip moves into the menu on the phone"
    assert "'chat-back'" in chrome, "back on every phone chat"
    spin = [e for e in _doc() if e["attrs"].get("id") == "top-spin"]
    assert spin and spin[0]["attrs"].get("role") == "status" and "phone-only" in spin[0]["attrs"].get("class", "")
    blk = _d1_phone_css(css)
    assert re.search(r"\[data-phone-chat\] \.title-btn \{[^}]*flex-direction: column", blk), "two lines, centred"
    assert _px_var(css, "--phone-head-h") == 48, "still one 48 px row"
    work = _fn(js, "chatWorking")
    assert "seatForChat(" in work and "S.pLive" in work


def test_proto_d_bubbles():
    blk = _d1_phone_css()
    user = _css_rule(blk, '.frame[data-form="phone"] .turn.user .body')
    assert user and "border-radius" in user and "background" in user, "the person's turns are bubbles"
    side = _css_rule(blk, '.frame[data-form="phone"] .turn.user')
    assert side and "align-items: flex-end" in side, "on the right"
    asst = _css_rule(blk, '.frame[data-form="phone"] .turn.asst')
    assert asst and "max-width: none" in asst, "replies full width"
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", blk):
        if ".turn.asst" in sel and ".body" in sel:
            assert "background:" not in body and "border:" not in body, "a reply has no card: %s" % sel.strip()
    meta = _css_rule(blk, '.frame[data-form="phone"] .turn.asst .rail-line')
    assert meta and "text-transform: none" in meta, "the seat, model and time as one quiet line"
    quiet = _css_rule(blk, '.frame[data-form="phone"] .joblink')
    assert quiet and "background: transparent" in quiet, "job cards kept but quieter"


def test_proto_d_jump_latest():
    js, css = _script(), _style()
    assert re.search(r"const NEAR_END\s*=\s*\d+;", js)
    step = _fn(js, "streamStep")
    assert "< NEAR_END" in step, "a reply arriving while scrolled up never moves the view"
    assert "syncJump(" in step, "and the jump button shows"
    sj = _fn(js, "syncJump")
    assert "NEAR_END" in sj and "jump.hidden =" in sj and "dataset.new" in sj
    assert "syncJumps()" in _fn(js, "render")
    assert re.search(r"addEventListener\('scroll'[^\n]*\n(?:[^\n]*\n){0,3}[^\n]*syncJump\(", js)
    for e in _doc():
        if e["attrs"].get("data-act") == "jump":
            assert e["attrs"].get("aria-label"), "the round button keeps its name"
    rnd = _css_rule(_d1_phone_css(css), '.frame[data-form="phone"] .jump')
    assert rnd and "border-radius: 50%" in rnd and "var(--comp-h" in rnd, "round, above the composer"


def test_proto_d_send_disabled():
    js = _script()
    sync = _fn(js, "syncSend")
    assert "S.form === 'phone'" in sync and ".trim()" in sync and "aria-disabled" in sync
    assert "syncSend()" in _fn(js, "render")
    assert re.search(r"if \(t\.tagName === 'TEXTAREA'\) \{[^\n]*syncSend\(\)", js), "every keystroke re-checks"
    els = _doc()
    marked = {e["attrs"].get("data-act") for e in els if "data-needs-text" in e["attrs"]}
    assert marked == set(NEEDS_TEXT_ACTS), marked ^ set(NEEDS_TEXT_ACTS)
    for e in els:
        if e["attrs"].get("data-act") in ("p-stop", "stop", "resume"):
            assert "data-needs-text" not in e["attrs"], "Stop and Resume never wait for words"
    rnd = _css_rule(_d1_phone_css(), '.frame[data-form="phone"] .composer .cbtn.send')
    assert rnd and "border-radius: 50%" in rnd
    for act in ("attach", "mic"):
        b = [e for e in els if e["attrs"].get("data-act") == "c-" + act]
        assert len(b) == 3 and all("phone-only" in e["attrs"].get("class", "") for e in b), act


def test_proto_d_desktop_chat_same():
    js, css = _script(), _style()
    assert _unscoped_selectors(_d1_phone_css(css)) == [], "every D1-D5 rule is phone-only"
    fold = _fn(js, "foldHtml")
    assert "S.form === 'phone'" in fold and "esc(e.sum)" in fold, "the desktop job fold keeps its own words"
    assert "S.form === 'phone' ? pillText(" in _fn(js, "chipText"), "the desktop chip keeps its label"
    for e in _doc():
        if e["attrs"].get("data-act") in NEEDS_TEXT_ACTS:
            assert e["text"].strip(), "the desktop button keeps its word"
    cw = _css_rule(_d1_phone_css(css), '.frame[data-form="phone"] .composer .cbtn.send .cw')
    assert cw and "clip" in cw, "the words hide on the phone only"
    assert "const off = S.form === 'phone' && empty;" in _fn(js, "syncSend"), "send is never disabled on the desktop"


# -- the model picker (D6) and the seat sheet from the chat (D7)

def test_proto_d_picker_gemini():
    js = _script()
    rows = _model_rows(js)
    names = " ".join(r for r in rows if "prov: 'google'" in r)
    assert "Gemini 3 Pro" in names and "Gemini 3 Flash" in names, "Gemini listed under Google"
    order = re.findall(r"\['(\w+)',\s*'([^']+)'\]", _list_literal(js, "MODEL_GROUPS"))
    keys = [k for k, _ in order]
    assert keys[:2] == ["anthropic", "google"] and keys[-1] == "local", order
    assert ("local", "On this PC") in order
    pick = _fn(js, "pickerHtml")
    # part d3: the picker opens on the entries; one entry's page lists its provider's models
    assert "entriesHtml(" in pick and "entryPageHtml(" in pick
    assert "modelRowHtml(" in _fn(js, "entryModelsHtml") and re.search(r"function groupWord\(prov\) \{[^\n]*MODEL_GROUPS", js)
    assert rows and all("prov: '" in r for r in rows), "every model names its provider"
    assert {re.search(r"prov: '(\w+)'", r).group(1) for r in rows} <= set(keys)


def test_proto_d_picker_rows_by_profile():
    js = _script()
    pro = _profile(js, "gemini-3-pro")
    assert "level: 'Thinking level'" in pro and "temp: [0, 2]" in pro and "topP: true" in pro
    opus = _profile(js, "opus-5-5")
    assert "thinking: true" in opus and "temp:" not in opus, "Claude: effort and thinking"
    rows = _fn(js, "pickerSettingsHtml")
    for need in ("p.temp ?", "p.topP ?", "p.thinking ?", "p.level ||", 'type="range"'):
        assert need in rows, need
    for bad in ("'gemini", "'opus", "'fable", "'haiku", "google", "anthropic"):
        assert bad not in rows, "rows come from the profile, never a model list: %s" % bad
    # one profile, two screens: the chat picker and the seat sheet agree on every Gemini model
    for model in ("gemini-3-pro", "gemini-3-flash"):
        a, b = _profile(js, model), _seat_profile(js, model)
        assert b, model
        for key in ("efforts", "level", "thinking", "temp", "topP"):
            ka = re.search(r"\b%s:\s*(\[[^\]]*\]|'[^']*'|\w+)" % key, a)
            kb = re.search(r"\b%s:\s*(\[[^\]]*\]|'[^']*'|\w+)" % key, b)
            assert ka and kb and ka.group(1) == kb.group(1), (model, key)
    assert "p.level ||" in _fn(js, "seatEffortHtml"), "the seat sheet names the level the same way"


def test_proto_d_picker_no_key():
    js = _script()
    assert re.search(r"xai:\s*null", _const(js, "SEAT_KEYS"))
    assert any("prov: 'xai'" in r for r in _model_rows(js)), "a provider with no key has a model listed"
    row = _fn(js, "modelRowHtml")
    assert "modelHasKey(" in row and "Add a key" in row and 'data-act="model-addkey"' in row
    assert 'aria-disabled="true"' in row, "its model cannot be picked until then"
    sw = _fn(js, "switchModel")
    assert "modelRefusal(" in sw and "return;" in sw.split("modelRefusal(")[1][:160]
    assert "if (!modelHasKey(m.prov)) return " in _fn(js, "modelRefusal"), "a no-key model is refused, with why"
    hk = _fn(js, "modelHasKey")
    assert "SEAT_KEYS[" in hk and "'local'" in hk


def test_proto_d_picker_unknown_model():
    js = _script()
    models = re.findall(r"id:\s*'([\w.-]+)'", _const(js, "MODELS"))
    profiles = set(re.findall(r"'([\w.-]+)':\s*\{\s*efforts:", _const(js, "PROFILES")))
    assert [m for m in models if m not in profiles], "a sample model with no profile"
    floor = _const(js, "SAFE_FLOOR")
    assert "temp: [0, 1]" in floor and "floor: true" in floor
    rows = _fn(js, "pickerSettingsHtml")
    line = [ln for ln in rows.splitlines() if "if (p.floor)" in ln]
    assert line and "tempRow(" in line[0] and "replyRow(" in line[0], "the floor: temperature and longest reply"
    for other in ("levelRow(", "thinkRow(", "topPRow("):
        assert other not in line[0] and other in rows, other


def test_proto_d_picker_remembers():
    js = _script()
    sw = _fn(js, "switchModel")
    assert "S.modelMem[" in sw and "mem[cur.model] = cur" in sw and "mem[model]" in sw, \
        "leaving a model keeps its settings; coming back restores them"
    assert "modelMem: {}" in js


def test_proto_d_picker_per_chat():
    js = _script()
    sw = _fn(js, "switchModel")
    assert "S.chatModel[chatId] =" in sw and "S.modelDefault =" not in sw, "a switch stays in its chat"
    assert "S.modelMem[chatId]" in sw
    assert 'data-chat="${chatId}"' in _fn(js, "modelRowHtml")
    assert "'pick-model': (t) => switchModel(t.dataset.chat, t.dataset.m)" in js


def test_proto_d_switch_line():
    js = _script()
    sw = _fn(js, "switchModel")
    assert "switchLine(" in sw and "render()" in sw
    line = _fn(js, "switchLine")
    assert "Switched to " in line
    for where in ("S.extraTurns.sup", "S.pturns[", "S.cliLog["):
        assert where in line, where
    assert "sysLineHtml(" in _fn(js, "supTurn") and "sysLineHtml(" in _fn(js, "pTurnHtml")
    assert "switchLine(" in _fn(js, "backToDefault"), "back to the default model says so too"
    assert "chipText(" in _fn(js, "renderPchat") and "chipText(" in _fn(js, "renderChat"), \
        "the pill shows the new model"


def test_proto_d_seat_from_chat():
    js = _script()
    more = _fn(js, "moreHtml")
    assert "phoneChatItemsHtml(" in more
    items = _fn(js, "phoneChatItemsHtml")
    assert "seatForChat(" in items and 'data-act="seat-open"' in items and "Seat settings" in items
    assert 'data-pop="model"' in items, "a chat with no seat opens its model settings instead"
    assert "Rename" in items and 'data-act="rename-ask"' in items
    assert "s.chat === c.id" in _fn(js, "seatForChat")
    i_items, i_rest = more.find("phoneChatItemsHtml("), more.find('data-act="loop-switch"')
    assert 0 <= i_items < i_rest, "the chat's own items first, then the moved controls"


def test_proto_d_hunted_cases():
    """Cases found while building d1, beyond the class-probed list."""
    js, css = _script(), _style()
    # Claude Code runs Claude models only: its picker never offers Gemini, and a switch there is refused
    # (part d3: the picker's first level is the entries, so the filter reads each entry's provider)
    assert "c.backend === 'cc'" in _fn(js, "modelRefusal") and "c.backend === 'cc'" in _fn(js, "entriesHtml")
    assert "entryList().filter((e) => !cc || e.prov === 'anthropic')" in _fn(js, "entriesHtml")
    # a rename to nothing is refused with why; a worker chat keeps its job's name
    ren = _fn(js, "renameChat")
    assert "Give the chat a name." in ren and "c.kind !== 'your'" in ren
    # switching back and forth leaves one line, not a pile; a return to where it was leaves none
    assert "last.sys" in _fn(js, "switchLine")
    assert "if (was === model) return;" in _fn(js, "switchLine")
    # a pasted name past the cap is refused with why, not cut silently
    assert "v.length > TITLE_MAX" in ren and re.search(r"const TITLE_MAX = \d+;", js)
    # top-p out of 0..1 (a stored or pasted value) is clamped, and a model without it keeps none
    norm = _fn(js, "normalizeModel")
    assert "Math.min(1, Math.max(0, v))" in norm and "delete out.topP" in norm
    # a long summary clips its words, never the counts or the chevron
    assert "flex: none" in (_css_rule(css, ".tf-diff") or "")
    assert "text-overflow: ellipsis" in (_css_rule(css, ".tf-sum") or "")
    # a tool the summary does not know is still counted
    assert "other" in _const(js, "TOOL_WORDS") and "TOOL_KIND[" in _fn(js, "toolSteps")
    # the job chat's folds read the same summary on the phone
    assert "toolFoldHtml(" in _fn(js, "foldHtml")
    # a slider drag re-paints its number without re-drawing the picker under the finger
    assert "data-mf" in _fn(js, "pickerSettingsHtml")
    assert re.search(r"if \(t\.dataset && t\.dataset\.mf\)", js)
    # the spinner stops under reduced motion
    rm = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n\}", css, re.S).group(1)
    assert "#top-spin" in rm


def test_d1_checkers_catch_bad_samples():
    block = '.frame[data-form="phone"] .a { x: 1 }\n.b, .frame[data-form="phone"] .c { y: 2 }'
    assert _unscoped_selectors(block) == [".b"]
    assert _unscoped_selectors('/* .z { } */ .frame[data-form="phone"] .a { x: 1 }') == []
    css = 'a{}' + D1_PHONE_START + '.frame[data-form="phone"] .q { }' + D1_PHONE_END
    assert ".q" in _d1_phone_css(css)


# ---------------------------------------------------------------- part d2: the timeline chart back, polished
# Plan: Part d, sheet livework-proto-d2 (D8-D10) and the part d Inputs table rows for d2. The chart replaces part
# c's compact timeline rows; the List view keeps the job of showing every job as a row.

def test_proto_d_chart_empty():
    js = _script()
    tl = _fn(js, "timelineHtml")
    m = re.search(r"if \(!list\.length\) return emptyState\((.*?)\);", tl)
    assert m, "no jobs: an empty state, never an empty grid"
    assert tl.index("emptyState(") < tl.index("tlc-"), "the empty state comes before any chart markup"
    words = m.group(1)
    assert "No jobs on the timeline yet" in words
    for what in ("bar", "days", "started", "cost", "tries"):
        assert what in words, "the empty state says what will show: %s" % what
    assert "draw([], ask)" in _fn(js, "renderPlan"), "the empty plan draws the chart's own empty state"


def test_proto_d_chart_running_to_now():
    js = _script()
    sp = _fn(js, "chartSpan")
    # fix round 1: only a running job (CHART_RUNNING_ST) runs to now; a stopped one ends at its last try
    assert "const now = toMins(nowAt());" in sp and "r.end ? toMins(r.end) : running ? now : " in sp, \
        "no finish time while it runs: the bar runs to now"
    tl = _fn(js, "timelineHtml")
    assert "const nowX = chartX(toMins(nowAt()), range.first)" in tl, "the Today line sits at the current minute"
    assert "0.57" not in tl, "never a fixed guess at the time of day"
    assert "still going" in _fn(js, "chartBar"), "a bar still running says so in its spoken name"


def test_proto_d_chart_many():
    js, css = _script(), _style()
    m = re.search(r"const HUGE_PLAN_DAYS\s*=\s*(\d+);", js)
    assert m and int(m.group(1)) >= 21, "the 60-job sample runs over three weeks"
    assert "HUGE_PLAN_DAYS" in _fn(js, "hugeExtras")
    rg = _fn(js, "chartRange")
    assert "DAYS.length" not in rg and "j.when[1]" in rg and "r.end" in rg, "the days come from the jobs"
    assert "DAY_ZERO" in _fn(js, "dayName"), "a day past the sample week still has its date"
    for name in ("dayTime", "shortDay", "etaText"):
        assert "dayName(" in _fn(js, name) and "DAYS[" not in _fn(js, name), "%s says the real date" % name
    assert "dayName(" in _fn(js, "chartHeadHtml")
    sc = _css_rule(css, ".tlc-scroll")
    assert sc and "overflow: auto" in sc and "max-height" in sc, "the days scroll inside the chart only"
    assert "min-width: 0" in (_css_rule(css, ".tlc") or ""), "the chart never widens the page"
    nm = _css_rule(css, ".tlc-name")
    assert nm and "position: sticky" in nm and "left: 0" in nm, "the job names stay pinned"
    hd = _css_rule(css, ".tlc-head")
    assert hd and "position: sticky" in hd and "top: 0" in hd, "the days stay in view"
    assert "text-overflow: ellipsis" in (_css_rule(css, ".tlc-nm") or ""), "a long name ends in an ellipsis"
    assert 'title="${esc(j.name)}"' in _fn(js, "chartBar"), "the full name is one hover away"
    assert "height: var(--tl-row)" in (_css_rule(css, ".tlc-row") or ""), "steady row heights"
    assert "height: var(--tap)" in (_css_rule(css, '.frame[data-form="phone"] .tlc-row') or ""), "phone rows are 44 px"


def test_proto_d_chart_label_outside():
    js, css = _script(), _style()
    side = _fn(js, "chartLabelSide")
    assert "bw >= labPx" in side and "'after'" in side and "'in'" in side
    bar = _fn(js, "chartBar")
    assert "chartLabelSide(" in bar and "lab-${side}" in bar
    lab = _css_rule(css, ".tlc-lab")
    assert lab and "white-space: nowrap" in lab, "a label stays on one line"
    assert "overflow" not in lab and "ellipsis" not in lab, "a label is never clipped"
    assert "overflow" not in (_css_rule(css, ".tlc-bar") or "x"), "the bar never clips its label"
    after = _css_rule(css, ".tlc-bar.lab-after .tlc-lab")
    assert after and "left: calc(var(--bw) + " in after, "a label that does not fit sits beside the bar"
    tl = _fn(js, "timelineHtml")
    assert "const tail = bars.reduce((m, b) => Math.max(m, b.labPx), 0) + CHART_LABEL_GAP * 2;" in tl \
        and "--tlc-tail:${tail}px" in tl, "room after the last day holds the widest label"
    assert "var(--tlc-tail)" in (_css_rule(css, ".tlc-grid") or ""), "the chart's width counts that room"


def test_proto_d_chart_keeps_open():
    js = _script()
    assert re.search(r"tlPick:\s*null", _const(js, "S")), "the open detail lives in the page state"
    assert "tlPick" not in _act(js, "planview"), "switching views never closes the detail"
    tl = _fn(js, "timelineHtml")
    assert "S.tlPick" in tl and "tlPanelHtml(" in tl, "the chart draws the detail that was open"
    assert "tlPick" not in _fn(js, "renderPlan") and "tlPick" not in _fn(js, "setForm")


def test_proto_d_chart_tries():
    js, css = _script(), _style()
    row = _obj_row(js, "RUNS", "pageready-c")
    assert len(re.findall(r"\bst: '", row)) == 3, "a sample job with three tries"
    sg = _fn(js, "chartSegs")
    assert "r.tries" in sg and "tries[i + 1]" in sg, "each try runs until the next one starts"
    bar = _fn(js, "chartBar")
    assert "chartSegs(" in bar and 'class="tlc-seg st-${s.st}"' in bar, "each try is a segment, coloured by its result"
    assert "tries" in bar, "the bar's spoken name counts its tries"
    assert "jobDetailHtml(j)" in _fn(js, "tlPanelHtml"), "the detail lists each try with its result"
    assert re.search(r"\.tlc-seg \+ \.tlc-seg\s*\{[^}]*margin-left", css), "a notch where a new try starts"


def test_proto_d_chart_opens_today():
    js = _script()
    ts = _fn(js, "tlScrollToday")
    assert "const x = Number(sc.dataset.todayX)" in ts, "the scroll target is today's line"
    assert "const left = Math.max(0, x - lead);" in ts and "else sc.scrollLeft = left;" in ts
    assert not re.search(r"scrollLeft\s*=\s*0\b", js), "never pinned to the first day"
    tl = _fn(js, "timelineHtml")
    assert 'data-today-x="${nowX}"' in tl
    after = _fn(js, "tlAfterDraw")
    assert "TL_VIEW.live && TL_VIEW.key === key" in after and "tlScrollToday(" in after, \
        "a fresh chart opens on today; a redraw while you look keeps your place"
    assert "tlAfterDraw(" in _fn(js, "renderPlan")
    assert "TL_VIEW.live = false" in _fn(js, "render"), "leaving the plan means coming back opens on today"
    assert "tlZoom()" in _fn(js, "tlKey") and "S.sample" in _fn(js, "tlKey"), "a new zoom or sample opens on today"
    assert "tlScrollToday(" in _act(js, "tl-today"), "a Today button brings it back"


def test_proto_d_chart_bar_detail():
    js, css = _script(), _style()
    bar = _fn(js, "chartBar")
    assert re.search(r'<button type="button" class="tlc-bar[^"]*" data-act="tl-pick" data-job="\$\{j\.id\}"', bar)
    assert "aria-pressed=" in bar and "aria-label=" in bar
    assert "pickTl(" in _act(js, "tl-pick")
    p = _fn(js, "pickTl")
    assert "S.tlPick = id" in p and "S.form === 'phone'" in p and "openSheet('jobinfo', id)" in p, \
        "a sheet on the phone, a panel on the desktop"
    panel = _fn(js, "tlPanelHtml")
    assert 'data-act="tl-close"' in panel and "aria-label=" in panel
    assert "closeTl(" in _act(js, "tl-close")
    assert re.search(r"ev\.key === 'Escape' && tlPanelShown\(\)", js), "Esc closes the panel (fix round 1: when shown)"
    assert "S.form === 'desktop'" in _fn(js, "timelineHtml"), "the panel is the desktop's; the phone uses the sheet"
    assert _css_rule(css, ".tlc-panel") is not None
    assert re.search(r"@container \(max-width: \d+px\)\s*\{[^@]*\.tlc-body", css), "a narrow window stacks the panel"


def test_proto_d_chart_state_words():
    js, css = _script(), _style()
    bar = _fn(js, "chartBar")
    assert "statusBadge(" in _fn(js, "chartLabel"), "the label says the state in icon and word"
    assert 'data-st="${k}"' in bar and ".icon" in bar, "the row and the pinned name carry the state too"
    lg = _fn(js, "chartLegendHtml")
    assert "ORDER" in lg and "statusBadge(" in lg and "Today" in lg and "try" in lg, "a legend for every mark"
    assert "chartLegendHtml(" in _fn(js, "timelineHtml")
    assert "currentColor" in (_css_rule(css, ".tlc-seg") or ""), "a segment takes its state's colour"
    assert "dashed" in (_css_rule(css, ".tlc-segs.planned") or ""), "a job not started yet is a dashed plan"


def test_proto_d_chart_polish():
    js, css = _script(), _style()
    assert re.search(r"const CHART_DAY_PX = \{ day: \d+, week: \d+ \};", js), "Day and Week zoom"
    tl = _fn(js, "timelineHtml")
    assert 'data-act="tl-zoom"' in tl and 'data-act="tl-today"' in tl
    assert "S.tlZoom = " in _act(js, "tl-zoom")
    assert re.search(r"tlZoom:\s*null", _const(js, "S"))
    assert 'role="region"' in tl and 'tabindex="0"' in tl, "the scrolling chart is reachable by keyboard"
    assert "reduceMotion.matches" in _fn(js, "tlScrollToday"), "no smooth scroll under reduced motion"
    rm = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*?)\n\}", css, re.S).group(1)
    assert ".tlc-panel" in rm
    tap = " ".join(re.findall(r'\.frame\[data-form="phone"\] ([^{]+)\{[^}]*min-height: var\(--tap\)', css))
    for cls in (".tlc-bar", ".tlc-tools .sbtn", ".tlc-tools .seg button"):
        assert cls in tap, "a 44 px phone target: %s" % cls
    # the compact rows are gone from the timeline; the List view shows every job as a row
    for gone in ("tl-toggle", "function tlRow", "tlOpen"):
        assert gone not in js, gone


def test_proto_d2_hunted_cases():
    """Cases found while building d2, beyond the class-probed list."""
    js = _script()
    sp = _fn(js, "chartSpan")
    # a job not started yet whose planned day has begun can only start from now: its plan never sits in the past
    assert "Math.max(j.when[0] * 1440, now)" in sp
    # a finish recorded before its start (a bad record) never draws a bar backwards
    assert "Math.max(to, from)" in sp
    # a job started by hand this minute still has a bar you can see and tap
    assert "Math.max(CHART_MIN_BAR" in _fn(js, "chartBar")
    # ...and a running bar that short grows back from the now line, never past it into the future (found by the smoke)
    # (fix round 1: a short stopped or finished bar near now grows back from the line too)
    assert "const x = span.open ? x1 - bw : span.planned ? x0 : Math.min(x0, nowX - bw);" in _fn(js, "chartBar")
    # a redraw (a Play tick) while the sheet is open still hands focus back to the same bar when it closes
    assert "restoreFocus(focusSig(back))" in _fn(js, "closeSheet")
    # the bar keeps only steady data attributes, so focus finds it again after a redraw
    tag = re.search(r'<button type="button" class="tlc-bar[^>]*>', _fn(js, "chartBar")).group(0)
    assert re.findall(r"data-[\w-]+", tag) == ["data-act", "data-job"], tag
    # a picked job hidden by a phase filter hides the panel without forgetting the pick
    assert "list.find((j) => j.id === S.tlPick)" in _fn(js, "timelineHtml")
    # the header's days and the bars use one day width
    assert "--tlc-day" in _fn(js, "timelineHtml")
    # the 60-job sample's words match its three weeks
    assert "day 3 of about 21" in _obj_row(js, "PLAN_META", "huge")
    # closing the panel puts focus back on its bar, not on the page
    assert ".focus(" in _fn(js, "closeTl")


# -- part d2, fix round 1: SUPERVISOR's look in a real browser and the reader at the land

def test_proto_d2f_panel_comes_into_view():
    js = _script()
    pick = _fn(js, "pickTl")
    assert "tlPanelIntoView()" in pick, "opening the panel on the desktop brings it into view"
    assert pick.index("render()") < pick.index("tlPanelIntoView()"), "after the panel is drawn"
    v = _fn(js, "tlPanelIntoView")
    assert "$('#tlc-panel')" in v
    assert "p.getBoundingClientRect().top >= sc.getBoundingClientRect().bottom" in v, \
        "it knows when the panel stacked under the chart"
    assert "p.scrollIntoView({ block: 'nearest', behavior: reduceMotion.matches ? 'auto' : 'smooth' })" in v, \
        "a stacked panel is scrolled into view, instantly under reduced motion"
    assert "[data-act=\"tl-close\"]" in v and ".focus({ preventScroll: true })" in v, \
        "focus lands on the panel's Close, so a keyboard user is on it"
    assert ".focus(" in _fn(js, "closeTl"), "Close and Esc still give focus back to the bar"


def test_proto_d2f_stopped_job_ends_at_last_try():
    js = _script()
    m = re.search(r"const CHART_RUNNING_ST = \[([^\]]*)\];", js)
    assert m, "the states that still run to now are named in one place"
    assert sorted(re.findall(r"'(\w+)'", m.group(1))) == ["checking", "waiting", "working"]
    assert "CHART_RUNNING_ST.includes(j.status)" in _fn(js, "runsOn")
    sp = _fn(js, "chartSpan")
    assert "const running = runsOn(j);" in sp
    assert "const to = r.end ? toMins(r.end) : running ? now : chartStopAt(r, now).at;" in sp, \
        "only a running job runs to now; a stopped one ends at its last try"
    assert "open: !r.end && running" in sp, "a stopped bar is never drawn open on the line"
    st = _fn(js, "chartStopAt")
    for what in ("t.end", "t.mins", "CHART_STOP_STUB", "Math.min(now, "):
        assert what in st, "the stop: its last try's end, its start plus its time, a stub; never past now: %s" % what
    assert re.search(r"const CHART_STOP_STUB = \d+;", js)
    assert "mins: 5" in _obj_row(js, "RUNS", "liveout"), "liveout's one try records its 5 minutes"


def test_proto_d2f_stopped_job_words():
    js = _script()
    bar = _fn(js, "chartBar")
    assert "span.open ? 'still going' : chartStopWords(j, r)" in bar, "only a running bar says still going"
    words = _fn(js, "chartStopWords")
    assert "still going" not in words and "'stopped'" in words
    d = _fn(js, "jobDetailHtml")
    assert "runsOn(j)" in d and "chartStopWords(" in d, "the detail never says a stopped job is still going"


def test_proto_d2f_bar_toggles():
    js = _script()
    p = _fn(js, "pickTl")
    assert "if (S.tlPick === id && S.form === 'desktop') { closeTl(); return; }" in p, \
        "pressing the picked bar again closes its detail"
    cs = _fn(js, "closeSheet")
    assert "S.sheet === 'jobinfo' && S.form === 'phone' && S.tlPick === S.sheetJob" in cs
    assert "S.tlPick = null" in cs, "closing the phone sheet clears the pick"
    bar = _fn(js, "chartBar")
    assert "const pressed = pick && (S.form === 'desktop' || (S.sheet === 'jobinfo' && S.sheetJob === j.id));" in bar
    assert 'aria-pressed="${pressed}"' in bar, "a bar never says pressed with nothing open"


def test_proto_d2f_esc_only_when_shown():
    js = _script()
    line = re.search(r"if \(ev\.key === 'Escape' && [^\n]*closeTl\(\)", js)
    assert line and "tlPanelShown()" in line.group(0), "Esc closes the detail only when it is showing"
    v = _fn(js, "tlPanelShown")
    assert "$('#tlc-panel')" in v and "closest('[hidden]')" in v


def test_proto_d2f_pick_row_both_themes():
    css = _style()
    assert "var(--tlc-pick)" in (_css_rule(css, ".tlc-row[data-pick]") or ""), "the picked row has its own tint"
    assert "--tlc-pick: color-mix(in srgb, var(--accent) " in (_css_rule(css, ".tlc") or ""), \
        "an accent tint over the panel: it differs from the panel in both themes"
    assert "var(--raised)" not in (_css_rule(css, ".tlc-row[data-pick]") or "")


def test_proto_d2f_week_today_fits():
    css = _style()
    day = _css_rule(css, '.tlc[data-zoom="week"] .tlc-day')
    assert day and "padding: 6px 3px 7px" in day, "Week gives its day header more room for words"
    small = _css_rule(css, '.tlc[data-zoom="week"] .tlc-day small')
    assert small and "letter-spacing: 0" in small, "TODAY fits a 44 px day with no overflow"


def test_proto_d2f_segs_inside_bar():
    js, css = _script(), _style()
    bar = _fn(js, "chartBar")
    assert "const fit = parts.length * 4 - 2 <= bw;" in bar, "segments split only when every one fits"
    assert "fit ? parts : parts.slice(-1)" in bar, "too short: one segment for the last try"
    assert "overflow: clip" in (_css_rule(css, ".tlc-segs") or ""), "a segment never reaches past its bar"


def test_proto_d2f_today_then_play():
    js = _script()
    ts = _fn(js, "tlScrollToday")
    assert "TL_VIEW.x = left;" in ts, "the Today target is the kept place"
    assert "TL_VIEW.aimUntil = Date.now() + " in ts
    after = _fn(js, "tlAfterDraw")
    assert "Date.now() < TL_VIEW.aimUntil" in after, "a smooth scroll on its way is not recorded midway"
    assert "'scrollend'" in after
    assert re.search(r"aimUntil:\s*0", _const(js, "TL_VIEW"))


def test_proto_d2f_phone_zoom_beside_today():
    js, css = _script(), _style()
    tl = _fn(js, "timelineHtml")
    m = re.search(r'<div class="tlc-ctl"><div class="seg" role="group" aria-label="Zoom">(.*?)</div></div>', tl, re.S)
    assert m and 'data-act="tl-zoom"' in m.group(1) and 'data-act="tl-today"' in m.group(1), \
        "Day / Week and Today are one group that never splits"
    ctl = _css_rule(css, ".tlc-ctl")
    assert ctl and "flex: none" in ctl and "display: inline-flex" in ctl


# ---------------------------------------------------------------- part d3: entries, not models, in the picker
# Plan: Part d, sheet livework-proto-d3 (D11-D13) and the d3 row of the part d Inputs table. The picker's first level
# lists the person's named ENTRIES (Claude, Gemini, GPT, On this PC); inside an entry, any model its provider lists,
# with that model's profile rows. A change in a chat stays in that chat; "Make this Gemini's default" names the seats.

D3_CHAT_FNS = ("setChatModel", "switchModel", "setModelField", "pickEntry", "backToDefault")


def _entries(js):
    return _rows(js, "ENTRIES")


def _entry(js, eid):
    rows = [r for r in _entries(js) if re.match(r"\{ id: '%s'," % re.escape(eid), r)]
    assert rows, "no sample entry %s" % eid
    return rows[0]


def _literal_model_ids(js, prov=None):
    out = []
    for r in _model_rows(js):
        m = re.match(r"\{ id: '([\w.-]+)', prov: '(\w+)'", r)
        assert m, "a model row without its id and provider first: %s" % r[:80]
        if prov is None or m.group(2) == prov:
            out.append(m.group(1))
    return out


def _writes_entry(body):
    """True when a function body writes to an entry (its settings, model or name) or the entry list."""
    return bool(re.search(r"\.(set|model|name)\s*=(?!=)", body)) or "S.entries" in body


def test_proto_d3_entries_first():
    js = _script()
    names = [re.search(r"name: '([^']+)'", r).group(1) for r in _entries(js)]
    assert names[:3] == ["Claude", "Gemini", "GPT"] and "On this PC" in names, names
    for r in _entries(js):
        for need in ("prov: '", "model: '", "set: {", "project: '", "role: '"):
            assert need in r, (need, r[:60])
    pick = _fn(js, "pickerHtml")
    assert "entriesHtml(" in pick and "entryPageHtml(" in pick, "two levels: the entries, then one entry's page"
    first = _fn(js, "entriesHtml")
    assert "entryList()" in first and "entryRowHtml(" in first, "the first level lists the entries"
    assert "MODELS" not in first and "modelRowHtml(" not in first, "never the models at the first level"
    row = _fn(js, "entryRowHtml")
    assert 'data-act="pick-entry"' in row and "esc(e.name)" in row and 'role="radio"' in row
    assert "'pick-entry': (t) => pickEntry(t.dataset.chat, t.dataset.entry)" in js
    page = _fn(js, "entryPageHtml")
    assert "entryModelsHtml(" in page and "pickerSettingsHtml(" in page and 'data-act="pick-back"' in page
    assert "modelRowHtml(" in _fn(js, "entryModelsHtml")
    assert "MODELS.filter(" in _fn(js, "entryModels") and "e.prov" in _fn(js, "entryModels")
    assert "if (kind === 'model') return pickerHtml(chatId);" in _fn(js, "popHtml"), "the phone sheet shows the same pages"
    assert "S.pickOpen = null" in _fn(js, "openPop"), "the picker opens on the entries every time"


def test_proto_d3_pill_entry_model():
    js = _script()
    pill, chip = _fn(js, "pillText"), _fn(js, "chipLabel")
    for body in (pill, chip):
        assert "e.name" in body and "shortModel(" in body and " \u00b7 " in body, "the entry, then its model"
    assert "p.efforts.length > 1" in chip and "effort" not in pill, "the level on the desktop only"
    short = _fn(js, "shortModel")
    assert "startsWith(`${e.name} `)" in short, "Gemini 3.1 Pro in Gemini reads 3.1 Pro"
    assert "S.form === 'phone' ? pillText(" in _fn(js, "chipText")


def test_proto_d3_reply_names_model():
    js = _script()
    assert "model: replyLabel(c.id)" in _fn(js, "pSendTo"), "a reply keeps the model that wrote it"
    assert "model: replyLabel('sup')" in _fn(js, "supSay")
    for fn, var in (("pTurnHtml", "t"), ("supTurn", "m")):
        body = _fn(js, fn)
        assert "%s.model || REPLY_SEED_MODEL" % var in body, fn
        assert "chipLabel(" not in body, "%s never reads the live pill, which changes on a switch" % fn
    assert "modelLabel(" in _fn(js, "replyLabel") and "modelName(" in _fn(js, "modelLabel")
    assert re.search(r"const REPLY_SEED_MODEL = '[^']+';", js)
    assert len(re.findall(r"model: '[^']+'", _const(js, "P_SEED"))) >= 2


def test_proto_d3_chat_only():
    js = _script()
    for fn in D3_CHAT_FNS:
        assert not _writes_entry(_fn(js, fn)), "a change in a chat never writes to the entry: %s" % fn
    assert "S.chatModel[" in _fn(js, "setChatModel") and "S.chatModel[" in _fn(js, "setModelField")
    save = _fn(js, "saveAsDefault")
    assert "e.set = " in save and "e.model = " in save, "only Make default writes the entry"
    assert "A change here stays in this chat" in _fn(js, "entryFootHtml")


def test_proto_d3_per_chat():
    js = _script()
    mf = _fn(js, "modelFor")
    assert "S.chatModel[id]" in mf and "own.entry" in mf, "each chat keeps its own entry and model"
    pe = _fn(js, "pickEntry")
    assert "S.pickOpen = { chat: chatId" in pe
    assert "S.pickOpen.chat === chatId" in _fn(js, "pickerHtml"), "one chat's open entry never shows in another"
    assert 'data-chat="${chatId}"' in _fn(js, "entryRowHtml")
    sw = _fn(js, "switchModel")
    assert "mem[model].entry === eid" in sw, "a remembered model comes back only in the same entry"


def test_proto_d3_default_names_seats():
    js = _script()
    save = _fn(js, "saveAsDefault")
    assert "seatsOnEntry(" in save and "if (seats.length && !sure)" in save and "S.makeDef = " in save, \
        "the seats are named before saving"
    assert "seatWords(" in save, "and again in the saved note"
    conf = _fn(js, "makeDefConfirmHtml")
    assert "Also used by" in conf and "seatWords(" in conf and 'data-act="model-save-yes"' in conf
    assert "the loop's" in _fn(js, "seatWords")
    on = _fn(js, "seatsOnEntry")
    assert "seatSavedCfg(" in on and ".follow" in on and ".entry === " in on
    seed = _const(js, "SEAT_SEED")
    assert "entry: 'gemini'" in seed and "follow: true" in seed and "role: 'Reviewer'" in seed
    assert re.search(r"'model-save-yes': \(t\) => saveAsDefault\(t\.dataset\.chat, true\)", js)
    assert "seatFollowCfg(" in _fn(js, "seatSavedCfg"), "a seat that follows the entry reads its default"


def test_proto_d3_entry_no_key():
    js = _script()
    assert "prov: 'xai'" in _entry(js, "grok") and re.search(r"xai:\s*null", _const(js, "SEAT_KEYS"))
    row = _fn(js, "entryRowHtml")
    assert "entryHasKey(" in row and "key yet" in row
    page = _fn(js, "entryPageHtml")
    assert "keyAskHtml(" in page and "entryModelsHtml(" in page, "its models listed anyway"
    assert "entryHasKey(" not in _fn(js, "entryModelsHtml"), "no early return: the models show without a key"
    assert "S.keyAsk = " in _fn(js, "switchModel"), "picking one asks for the key"
    ask = _fn(js, "keyAskHtml")
    assert 'role="alert"' in ask and 'data-act="model-addkey"' in ask and 'data-act="keyask-no"' in ask
    assert "entryHasKey(e)" in _fn(js, "pickEntry"), "a no-key entry opens its page without switching"


def test_proto_d3_many_models():
    js = _script()
    assert "...openaiModels()," in _list_literal(js, "MODELS")
    fams = re.findall(r"\['[^']+', '\d{4}-\d{2}'\]", _const(js, "OPENAI_FAMS"))
    kinds = re.findall(r"\['[^']*', '[^']+'\]", _const(js, "OPENAI_KINDS"))
    assert len(fams) * len(kinds) >= 30, (len(fams), len(kinds))
    gen = _fn(js, "openaiModels")
    assert "OPENAI_FAMS" in gen and "OPENAI_KINDS" in gen and "prov: 'openai'" in gen and re.search(r"\bfam\b[,:]", gen)
    lst = _fn(js, "entryModelsHtml")
    assert "sortNewest(" in lst and "MANY_MODELS" in lst and ".fam" in lst, "grouped, newest first"
    assert "long" in lst and "Default" in lst and "entryModel(e)" in lst, "scrollable, the default marked"
    assert ".rel" in _fn(js, "sortNewest") and "sort(" in _fn(js, "sortNewest")
    assert re.search(r"const MANY_MODELS = \d+;", js)
    long_ = _css_rule(_style(), ".mlist.long")
    assert long_ and "max-height" in long_ and "overflow-y: auto" in long_


def test_proto_d3_no_entries():
    js = _script()
    first = _fn(js, "entriesHtml")
    assert "if (!entryList().length)" in first and "emptyState(" in first
    assert "Add an entry" in first and 'data-act="entry-add-go"' in first
    roster = _fn(js, "entriesRosterHtml")
    assert "emptyState(" in roster and 'data-act="entry-add"' in roster
    assert "if (!e) return" in _fn(js, "modelFor"), "no entries: a model-less state, never a crash"
    assert "No model yet" in _fn(js, "chipLabel") and "No model yet" in _fn(js, "pillText")
    for fn in ("pAct", "sendSup", "paneSend"):
        body = _fn(js, fn)
        a, b = body.find("noModelRefusal("), body.find("ta.value = ''")
        assert 0 <= a < b, "%s refuses before it clears the box, so the words stay" % fn


def test_proto_d3_unknown_model_floor():
    js = _script()
    assert "gemini-neon" in _literal_model_ids(js, "google")
    assert "'gemini-neon'" not in _const(js, "PROFILES") and "'gemini-neon'" not in _const(js, "SEAT_PROFILES")
    rows = _fn(js, "pickerSettingsHtml")
    line = [ln for ln in rows.splitlines() if "if (p.floor)" in ln]
    assert line and "modelName(m.model)" in line[0] and "safe settings" in line[0], "the floor, said by name"
    assert "ignoredRows(" in line[0], "and what it will not send"
    assert "profileFor(x.id).floor" in _fn(js, "modelRowHtml"), "the list row says so too"
    assert "no known profile" in _fn(js, "ignoredRows")
    # one profile, two screens: every Gemini and GPT model both tables know agrees on its controls
    a_keys, b_keys = set(_obj_keys(js, "PROFILES")), set(_obj_keys(js, "SEAT_PROFILES"))
    assert {"gemini-3-1-pro", "gpt-5-2"} <= a_keys & b_keys
    for model in a_keys & b_keys:
        if not (model.startswith("gemini") or model.startswith("gpt")):
            continue
        a, b = _profile(js, model), _seat_profile(js, model)
        for key in ("efforts", "level", "thinking", "temp", "topP"):
            ka = re.search(r"\b%s:\s*(\[[^\]]*\]|'[^']*'|\w+)" % key, a)
            kb = re.search(r"\b%s:\s*(\[[^\]]*\]|'[^']*'|\w+)" % key, b)
            assert (ka and ka.group(1)) == (kb and kb.group(1)), (model, key)


def test_proto_d3_default_gone():
    js = _script()
    local = _entry(js, "local")
    dflt = re.search(r"model: '([\w.-]+)'", local).group(1)
    assert dflt not in _literal_model_ids(js), "the sample default left the provider's list"
    em = _fn(js, "entryModel")
    assert "sortNewest(" in em and "[0]" in em, "it falls back to the newest listed"
    gone = _fn(js, "entryGoneNote")
    assert "no longer" in gone and "newest listed" in gone
    for fn in ("entryRowHtml", "entryPageHtml", "entriesRosterHtml"):
        assert "entryGoneNote(" in _fn(js, fn), fn
    assert "Default gone" in _fn(js, "entryStateHtml")


def test_proto_d3_ignored_setting_said():
    js = _script()
    one = _fn(js, "ignoredRow")
    assert 'class="prow ign"' in one and " disabled" in one and "why" in one
    many = _fn(js, "ignoredRows")
    assert "ignoredRow(" in many and "e.set[k]" in many and "not sent" in many
    ps = _fn(js, "pickerSettingsHtml")
    known = [ln for ln in ps.splitlines() if ln.strip().startswith("return levelRow()")]
    assert known and "ignoredRows(" in known[0], "a known model says what it will not send, not only the floor"
    assert "topP:" in _entry(js, "gpt") and "topP: false" in _profile(js, "gpt-5-2"), \
        "a sample: GPT carries top-p, GPT-5.2 does not take it"
    css = _style()
    assert _css_rule(css, ".prow.ign") is not None and _css_rule(css, ".ig-val:disabled") is not None


def test_proto_d3_one_shape():
    js = _script()
    assert len(re.findall(r"\bENTRIES\b", js)) == 2, "one sample shape, read once into the state"
    assert "entries: clone(ENTRIES)" in js
    for fn in ("entriesHtml", "entriesRosterHtml", "seatEntryHtml"):
        assert "entryList()" in _fn(js, fn), fn
    assert "S.entries" in _fn(js, "entryList")
    assert "SEAT_MODELS" not in js, "one provider list: the seat sheet reads MODELS too"


def test_proto_d3_settings_roster():
    js = _script()
    roster = [r for r in _settings(js)[0]["rows"] if r["id"] == "models.roster"]
    assert roster and "type: 'entries'" in roster[0]["src"] and roster[0]["label"] == "Your models"
    assert "r.type === 'entries'" in _fn(js, "wideHtml") and "entriesRosterHtml()" in _fn(js, "wideHtml")
    body = _fn(js, "entriesRosterHtml")
    for act in ("entry-edit", "entry-dup", "entry-remove", "entry-move", "entry-add"):
        assert 'data-act="%s"' % act in body, act
    assert "New chats" in body, "the first entry is where a new chat starts"
    save = _fn(js, "entrySave")
    assert "Give it a name" in save and "already" in save and "ENTRY_NAME_MAX" in save
    rem = _fn(js, "entryRemove")
    assert "seatsOnEntry(" in rem and "toast(" in rem and "() =>" in rem, "refused while a seat uses it; else Undo"
    assert "if (seats.length) {" in rem and "Seat settings first" in rem, "the refusal returns before the splice"
    form = _fn(js, "entryFormHtml")
    # aimakeup part b retires the form's "Role or instructions" box (the plan's "What goes"): the role and the
    # person's own prompt live in Who it is, and the form points there (test_proto_mk_two_doors)
    for f in ("name", "prov", "model"):
        assert 'data-ef="%s"' % f in form, f
    assert "maskKey(" in form, "the key shows masked"


def test_proto_d3_seat_sheet_entries():
    js = _script()
    rows = _fn(js, "seatModelRows")
    assert "seatEntryHtml(" in rows and "seatFollowHtml(" in rows
    assert 'data-seatf="entry"' in _fn(js, "seatEntryHtml")
    pick = _fn(js, "seatModelPickHtml")
    assert "entryModels(" in pick and "sortNewest(" in pick
    fc = _fn(js, "seatFollowCfg")
    assert "entryModel(" in fc and "e.set" in fc
    assert "follow = false" in _fn(js, "seatOwn")
    si = _fn(js, "seatInput")
    assert "setSeatEntry(" in si and "seatOwn(" in si


def test_d3_checkers_catch_bad_samples():
    js = "const ENTRIES = [\n  { id: 'a', name: 'A' },\n  { id: 'b', name: 'B' },\n];\n"
    assert _entry(js, "b").startswith("{ id: 'b'")
    try:
        _entry(js, "c")
    except AssertionError:
        pass
    else:
        raise AssertionError("_entry finds a missing entry")
    assert _writes_entry("e.set = x;") and _writes_entry("S.entries.push(x)") and _writes_entry("e.model = m;")
    assert not _writes_entry("if (cur.model === model) return;") and not _writes_entry("S.chatModel[id] = m;")


def test_proto_d3_hunted_cases():
    """Cases found while building d3, beyond the Inputs row."""
    js, css = _script(), _style()
    # an entry named after its model shows the name once, never "Gemini 3 Flash . Gemini 3 Flash"
    assert "name === e.name) return ''" in _fn(js, "shortModel")
    # two entries on one provider: the checked row is the chat's entry, not every entry with that model
    assert "m.entry === e.id" in _fn(js, "entryRowHtml")
    # a chat that comes back to an entry gets back what it left there; one that followed the default follows again
    rm = _fn(js, "rememberModel")
    assert "mem[`@${cur.entry}`]" in rm and "{ entry: cur.entry }" in rm
    assert "rememberModel(" in _fn(js, "pickEntry") and "rememberModel(" in _fn(js, "switchModel")
    assert "last.entry === e.id" in _fn(js, "pickEntry")
    # Claude Code with no Claude entry at all: said, and the chat answers on its own default
    assert "none of your entries is a Claude one" in _fn(js, "entriesHtml")
    assert "Claude Code default" in _fn(js, "chipLabel")
    # a provider that lists nothing right now: said on the entry's page, never an empty box
    assert "lists no models right now" in _fn(js, "entryModelsHtml")
    # Undo on Make default puts back the entry and this chat's own record
    save = _fn(js, "saveAsDefault")
    assert "own: S.chatModel[id]" in save and "S.chatModel[id] = was.own" in save
    # an entry removed while its Edit form is open: the form says so and keeps the words
    assert "removed while you edited it" in _fn(js, "entrySave")
    assert "S.entryForm.id === id" in _fn(js, "entryRemove")
    # a provider change on Edit drops the old project and says which model chats now use
    es = _fn(js, "entrySave")
    assert "e.project = ''" in es and "Chats on it now use" in es
    # duplicate names stay unique, ids too
    assert "copy ${n}" in _fn(js, "entryDup") and "uniqueEntryId(" in _fn(js, "entryDup")
    assert "for (let n = 2; entryById(id)" in _fn(js, "uniqueEntryId")
    # reorder at an end is said, not silent; the move keeps focus on the moved entry
    mv = _fn(js, "entryMove")
    assert "already at the top" in mv and ".focus(" in mv
    # a send with no model is refused before the box clears (the words stay); the refusal says what to do
    assert "Your message stays in the box" in _fn(js, "noModelRefusal") and "Your models" in _fn(js, "noModelRefusal")
    # the long list and its sticky family headings, and 44 px phone targets for every new control
    assert "position: sticky" in (_css_rule(css, ".mlist.long .mgh") or "")
    phone = _css_rule(css, '.frame[data-form="phone"] .mrow.erow') or ""
    assert "min-height: var(--tap)" in phone
    assert "min-height: var(--tap)" in (_css_rule(css, '.frame[data-form="phone"] .erow-set .sbtn') or "")


# ---------------------------------------------------------------- part d4: a calmer desktop (D14-D18)
# The LA 2026-11-27 09:29 and 09:37: the top bar's icons open and close the side bar, the side panel and the
# tools; every panel hides; the chat stays one centred column; Loop mode off leaves a chat-only app; every section
# folds. Desktop forms only (1280 and 1024); the phone form is unchanged.

D4_CSS_START = "/* ===== part d4: a calmer desktop"
D4_CSS_END = "/* ===== end part d4 */"
D4_PANELS = ("side", "rail", "term", "changes", "files")
# part e1 (E5): the side bar's groups follow the kinds -- d4's Seats section is the Loop group, and Claude Code
# and Files have their own
D4_SIDE_SECS = ("pinned", "chats", "cc", "loop", "files")
D4_PANEL_SECS = ("ctx", "needs", "plan", "outputs", "changed")
D4_DESK = '.frame[data-form="desktop"]'


def _d4_css(css=None):
    css = _style() if css is None else css
    a, b = css.find(D4_CSS_START), css.find(D4_CSS_END)
    assert 0 <= a < b, "the part d4 CSS block is missing"
    return css[a:b]


def _unscoped_desktop(block):
    """Selectors in a CSS block that are not scoped to the desktop form."""
    bad = []
    for sel, _body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", block, flags=re.S)):
        for s in sel.split(","):
            s = s.strip()
            if s and not s.startswith(D4_DESK):
                bad.append(s)
    return bad


def _topbar(text=None):
    text = _page() if text is None else text
    m = re.search(r'<header class="topbar">(.*?)</header>', text, re.S)
    assert m, "the app's top bar is missing"
    return m.group(1)


def _sidebar(text=None):
    text = _page() if text is None else text
    m = re.search(r'<nav class="side" aria-label="Main">(.*?)</nav>', text, re.S)
    assert m, "the side bar is missing"
    return m.group(1)


def _str_map(js, name):
    """`const NAME = { a: 'x', b: 'y' };` as a dict of its string values."""
    return dict(re.findall(r"(\w+):\s*'([^']*)'", _const(js, name)))


def _bool_map(js, name):
    """`const NAME = { a: true, b: false };` as a dict of booleans."""
    return {k: v == "true" for k, v in re.findall(r"(\w+):\s*(true|false)", _const(js, name))}


def _str_list(js, name):
    return re.findall(r"'([^']*)'", _const(js, name))


def _toggles(els=None):
    els = _doc() if els is None else els
    return [e for e in els if e["attrs"].get("data-act") == "panel"]


def test_proto_d4_no_storage():
    js = _script()
    assert _unwrapped_storage(js) == 0, "every storage use goes through the two wrapped helpers"
    rd = _fn(js, "readOpenMap")
    assert "Object.assign({}, defaults)" in rd, "the defaults come first: no storage means every panel at its default"
    assert re.search(r"try \{[^}]*JSON\.parse\(storeGet\(key\)", rd) and "catch" in rd, "torn JSON never throws"
    assert "storeSet(" in _fn(js, "writeOpenMap")
    assert "readOpenMap('panels', PANEL_DEFAULT)" in _fn(js, "readPanels")
    assert "readOpenMap('folds', FOLD_DEFAULT)" in _fn(js, "readFolds")
    assert re.search(r"panels: readPanels\(\)", js) and re.search(r"folds: readFolds\(\)", js)
    assert _str_list(js, "PANELS") == list(D4_PANELS)
    d = _bool_map(js, "PANEL_DEFAULT")
    assert d == {"side": True, "rail": True, "term": False, "changes": False, "files": False}, d


def test_proto_d4_bad_stored_state():
    js = _script()
    rd = _fn(js, "readOpenMap")
    assert "typeof saved !== 'object'" in rd and "Array.isArray(saved)" in rd, "a stored number or list is ignored"
    assert "Object.keys(defaults).forEach(" in rd, "only the known panels are read; an unknown key is ignored"
    assert "PANEL_STATES.includes(saved[k])" in rd, "a value that is not open or closed is ignored, that panel alone"
    assert _str_list(js, "PANEL_STATES") == ["open", "closed"]
    rp = _fn(js, "readPanels")
    assert "p.changes && p.files" in rp, "two tools stored open at once: one is kept, never both over the panel"
    assert "storeGet('rail') === 'off'" in rp, "the older rail choice is read once, when there is no panels record"
    wm = _fn(js, "writeOpenMap")
    assert "'open' : 'closed'" in wm, "only the two known words are ever written"


def test_proto_d4_wide_window_centred():
    js, css = _script(), _style()
    block = _d4_css(css)
    m = re.search(r"--read:\s*(\d+)ch", block)
    assert m and 60 <= int(m.group(1)) <= 80, "the reading width is about 72 characters"
    for sel in (".turn", ".composer .box", ".queue", ".recap"):
        body = _css_rule(block, "%s %s" % (D4_DESK, sel)) or ""
        assert "max-width: var(--read)" in body, sel
        assert "margin-left: auto" in body and "margin-right: auto" in body, "%s stays centred" % sel
    assert "max-width: none" not in block, "nothing in the desktop lets a line run across the window"
    wins = [int(x) for x in re.findall(r"\d+", _const(js, "WINS"))]
    assert 1920 in wins and 1024 in wins and 1280 in wins, wins
    assert "WINS.includes(w)" in _fn(js, "setWin")
    els = _doc()
    assert {"1024", "1280", "1920"} <= {e["attrs"].get("data-win") for e in els if e["tag"] == "button"}


def test_proto_d4_all_hidden():
    js, css = _script(), _style()
    base = _css_rule(css, D4_DESK) or ""
    assert "grid-template-columns: var(--side-w) minmax(0, 1fr) var(--right-w)" in base
    block = _d4_css(css)
    assert "--side-w: 0px" in (_css_rule(block, '%s[data-side="off"]' % D4_DESK) or "")
    assert "display: none" in (_css_rule(block, '%s[data-side="off"] .side' % D4_DESK) or "")
    assert "--right-w: 0px" in (_css_rule(block, '%s[data-rail="off"]' % D4_DESK) or "")
    af = _fn(js, "applyFrame")
    assert "f.dataset.side = S.panels.side ? 'on' : 'off'" in af
    assert "f.dataset.rail = rightView() ? 'on' : 'off'" in af
    rd = _fn(js, "renderDock")
    assert "S.panels.term" in rd and "dock.hidden" in rd, "the terminal shows only while it is open"
    for sel in (".composer", ".composer .box", ".composer textarea"):
        body = _css_rule(block, "%s %s" % (D4_DESK, sel)) or ""
        assert "display: none" not in body, "the composer is never hidden with the panels: %s" % sel
    for state in ('[data-side="off"]', '[data-rail="off"]', '[data-rov="on"]'):
        assert not re.search(r"%s[^{,]*\.(composer|main|turn)\b[^{]*\{[^}]*display:\s*none" % re.escape(state), block), state


def test_proto_d4_narrow_overlay():
    js, css = _script(), _style()
    assert re.search(r"const RAIL_OVER_W = 1100;", js)
    af = _fn(js, "applyFrame")
    assert "S.deskW < RAIL_OVER_W" in af and "f.dataset.rov" in af
    block = _d4_css(css)
    over = _css_rule(block, '%s[data-rov="on"] .rail' % D4_DESK) or ""
    assert "position: absolute" in over and "box-shadow" in over, "under 1100 px the panel opens over the chat"
    assert "--right-w: 0px" in (_css_rule(block, '%s[data-rov="on"]' % D4_DESK) or ""), "the chat keeps its width"
    key = _fn(js, "d4Key")
    esc_part = key[key.find("'Escape'"):]
    assert "'Escape'" in key and "!S.pop" in esc_part and "!S.sheet" in esc_part, "Esc closes a menu or a sheet first"
    assert "railOver()" in esc_part and "closeRight()" in esc_part
    assert "document.addEventListener('keydown', d4Key)" in js


def test_proto_d4_state_kept():
    js = _script()
    sp = _fn(js, "setPanel")
    assert "savePanels()" in sp, "each panel's open or closed is kept for the next visit"
    assert "setPanel(" in _fn(js, "togglePanelKey") and "setPanel(" in _fn(js, "closeRight")
    assert "writeOpenMap('panels', S.panels)" in _fn(js, "savePanels")
    tf = _fn(js, "toggleFold")
    assert "saveFolds()" in tf and "writeOpenMap('folds', S.folds)" in _fn(js, "saveFolds")
    # no other writer: the panel state changes only through setPanel
    rest = js.replace(sp, "")
    assert not re.search(r"S\.panels\.\w+\s*=(?!=)", rest), "one writer for the panel state"


def test_proto_d4_chat_only_no_loop():
    js = _script()
    assert _str_list(js, "LOOP_PLACES") == ["tasks", "loop"]
    chrome = _fn(js, "renderChrome")
    assert "b.hidden = !S.loopOn && LOOP_PLACES.includes(b.dataset.place)" in chrome, "no Loop or Tasks item"
    assert "chip.hidden = phoneChat ||" in chrome and "!S.loopOn" in chrome
    assert "$('#nav-chats-dot').hidden = !needs || !S.loopOn" in chrome
    side = _fn(js, "sideSecsHtml")
    assert "S.loopOn ? secHtml('loop'" in side, "no seats list (part e1: the Loop group)"
    assert "S.loopOn" in _fn(js, "panelAvailable") and "S.loopOn" in _fn(js, "rightView"), "no side panel, no toggle"
    assert "!panelAvailable(" in _fn(js, "renderToggles")
    assert "S.loopOn" in _fn(js, "titleHtml"), "no loop chip in the title"
    assert "S.loopOn &&" in _fn(js, "tabHtml"), "the Supervisor tab's needs-you count is the loop's"
    pal = _fn(js, "paletteList")
    assert "LOOP_CMDS" in pal and "!S.loopOn" in pal, "the palette offers no loop place"
    assert "LOOP_PLACES.includes(p)" in _fn(js, "goPlace")
    lm = _fn(js, "setLoopMode")
    assert "showChats()" in lm and "S.form === 'desktop'" in lm, "a loop screen gives way to the chats"
    assert "LOOP_PLACES.includes(PLACE_OF[S.screen])" in lm or "loopScreen(" in lm


def test_proto_d4_loop_back():
    js = _script()
    lm = _fn(js, "setLoopMode")
    for word in ("S.panels", "S.folds", "savePanels", "saveFolds", "S.placeLast", "S.secAll"):
        assert word not in lm, "Loop mode leaves %s alone, so on again everything is where it was" % word
    rv = _fn(js, "rightView")
    assert "S.panels.rail && S.loopOn" in rv, "the side panel's own state waits under Loop mode"


def test_proto_d4_toggles_named():
    js = _script()
    keys = _str_map(js, "PANEL_KEYS")
    assert set(keys) == set(D4_PANELS)
    bar = _topbar()
    tg = _toggles(_doc(bar))
    assert sorted(e["attrs"].get("data-panel") for e in tg) == sorted(D4_PANELS), "one toggle per panel, in the top bar"
    for e in tg:
        a = e["attrs"]
        k = a["data-panel"]
        assert "desk-only" in a.get("class", ""), k
        assert a.get("aria-label", "").strip(), k
        assert keys[k] in a.get("title", ""), "the tooltip says the shortcut: %s" % k
        assert a.get("aria-pressed") in ("true", "false"), k
        assert a.get("aria-keyshortcuts", "").strip(), k
    rt = _fn(js, "renderToggles")
    assert "panelShown(k)" in rt and "aria-pressed" in rt and "panelTitle(k)" in rt
    assert "PANEL_KEYS[k]" in _fn(js, "panelTitle")
    cmds = _const(js, "COMMANDS")
    for k in D4_PANELS:
        assert re.search(r"\['panel:%s', '[^']*\(%s\)'\]" % (k, re.escape(keys[k])), cmds), "the palette says %s" % k
    assert "k === 'panel'" in _fn(js, "runCommand")
    els = _doc(bar)
    nav = {e["attrs"].get("id"): e["attrs"] for e in els if e["attrs"].get("id") in ("tb-back", "tb-fwd")}
    assert nav["tb-back"].get("aria-keyshortcuts") == "Alt+ArrowLeft" and "Alt+Left" in nav["tb-back"].get("title", "")
    assert nav["tb-fwd"].get("aria-keyshortcuts") == "Alt+ArrowRight" and "Alt+Right" in nav["tb-fwd"].get("title", "")
    assert "data-i=\"sideL\"" in bar and "sideL:" in js and "sideR:" in js and "fwd:" in js


def test_proto_d4_one_control_each():
    text, js = _page(), _script()
    found = re.findall(r'data-panel="(\w+)"', text)
    assert sorted(found) == sorted(D4_PANELS), "exactly one open or close control per panel: %s" % found
    for gone in ("toggle-rail", "panel-toggle", "Show the panel", "Hide the panel"):
        assert gone not in text, "a second control for a panel: %s" % gone
    assert not re.search(r"S\.fPanelOn|S\.rail\b", js), "one state for each panel"
    assert "togglePanelKey('term')" in _fn(js, "togglePanel"), "the editor's Ctrl+J is the same terminal"
    key = _fn(js, "d4Key")
    for code in ("KeyB", "KeyJ", "KeyG", "KeyE"):
        assert code in key, code
    files_keys = js[js.find("if (S.screen !== 'files' || S.form !== 'desktop' || !S.folder) return;"):]
    files_keys = files_keys[:files_keys.find("});")]
    assert "togglePanel()" not in files_keys and "S.fSide = !S.fSide" not in files_keys, "no second key for a panel"


def test_proto_d4_demo_bar():
    js, css, text = _script(), _style(), _page()
    pbar = re.search(r'<header class="pbar">(.*?)</header>', text, re.S).group(1)
    ctls = pbar[pbar.find('id="pbar-ctls"'):]
    for need in ("data-sample=", "data-win=", "data-pc=", 'id="play-toggle"', "data-view=", "data-themeset="):
        assert need in ctls, "every demo control folds into the one Demo bar: %s" % need
    tg = [e for e in _doc(pbar) if e["attrs"].get("id") == "pbar-toggle"][0]
    assert tg["attrs"].get("aria-controls") == "pbar-ctls" and "aria-expanded" in tg["attrs"]
    assert tg["text"].strip() == "Demo", tg["text"]
    wide = css[:css.find("@media (max-width: 700px)")]
    assert "display: inline-flex" in (_css_rule(wide, ".pbar .pbar-toggle") or ""), "the toggle shows on a wide window"
    assert "display: none" in (_css_rule(wide, ".pbar-ctls") or ""), "folded by default"
    assert "display: flex" in (_css_rule(wide, ".pbar.open .pbar-ctls") or "")
    demo = js[js.find("/* part d4: the Demo bar"):]
    assert "storeGet('demo') === 'open'" in demo and "storeSet('demo'," in demo, "its open or folded is kept"
    assert "narrow()" in demo and "matchMedia('(max-width: 700px)')" in demo, "only the phone's drop-down closes itself"


def test_proto_d4_phone_same():
    css, text = _style(), _page()
    ph = _css_rule(css, '.frame[data-form="phone"]') or ""
    assert "grid-template-rows: 46px var(--phone-head-h) minmax(0, 1fr) 76px" in ph
    assert 'grid-template-areas: "status" "top" "main" "tabs"' in ph
    assert _unscoped_desktop(_d4_css(css)) == [], "every d4 layout rule is desktop-only"
    els = _doc(_topbar(text))
    by = {e["attrs"].get("id"): e["attrs"] for e in els if e["attrs"].get("id")}
    for pid in ("top-back", "top-spin", "top-details", "top-more", "top-inbox"):
        assert "phone-only" in by[pid].get("class", ""), "%s stays on the phone" % pid
    for tid, a in by.items():
        if tid.startswith("tb-") and not tid.endswith("-dot"):
            assert "desk-only" in a.get("class", ""), "%s is desktop-only" % tid
    js = _script()
    more = _fn(js, "moreHtml")
    assert 'data-sheet="details"' in more and 'data-act="loop-switch"' in more, "the phone's More menu is unchanged"
    assert "S.form === 'desktop'" in _fn(js, "renderDock")
    assert "S.form === 'desktop'" in _fn(js, "rightView")
    assert "S.form === 'desktop'" in _fn(js, "d4Key")


def test_proto_d4_sections_fold():
    js = _script()
    assert _str_list(js, "SIDE_SECS") == list(D4_SIDE_SECS)
    assert _str_list(js, "PANEL_SECS") == list(D4_PANEL_SECS)
    sec = _fn(js, "secHtml")
    for need in ('data-act="sec-fold"', 'aria-expanded="${open}"', 'aria-controls="sec-${k}"', 'class="sec-n"',
                 'class="sec-l"', "I.chevd"):
        assert need in sec, need
    assert "S.folds[k]" in sec
    tf = _fn(js, "toggleFold")
    assert "S.folds[k] = !S.folds[k]" in tf and "saveFolds()" in tf
    side = _fn(js, "sideSecsHtml")
    for k in D4_SIDE_SECS:
        assert "secHtml('%s'" % k in side, k
    panel = _fn(js, "sidePanelHtml")
    for k in D4_PANEL_SECS:
        assert "secHtml('%s'" % k in panel, k
    assert "'sec-fold': (t) => toggleFold(t.dataset.sec)" in js
    assert "rcard" not in panel, "the side panel is labelled lists, not cards"


def test_proto_d4_show_all():
    js = _script()
    assert re.search(r"const SEC_ROWS = 5;", js)
    sec = _fn(js, "secHtml")
    assert "rows.slice(0, SEC_ROWS)" in sec and "S.secAll[k]" in sec
    assert "Show all ${rows.length}" in sec and "Show fewer" in sec
    assert "rows.length > SEC_ROWS" in sec, "a short list has no Show all"
    assert "'sec-all': (t) =>" in js


def test_proto_d4_section_defaults():
    js = _script()
    d = _bool_map(js, "FOLD_DEFAULT")
    assert set(d) == set(D4_SIDE_SECS + D4_PANEL_SECS), d
    assert {k for k, v in d.items() if v} == {"chats", "cc", "needs"}, "Chats, Claude Code and Needs you open; the rest folded"


def test_proto_d4_pill_follows_chat():
    js = _script()
    r = _fn(js, "render")
    assert "syncPills()" in r, "every render re-reads each pill from its chat"
    sp = _fn(js, "syncPills")
    assert "mchip[data-pop=\"model\"]" in sp and "chipText(" in sp and "chipLabel(" in sp
    assert "m.dataset.chat" in sp
    g = _fn(js, "go")
    # SUPERVISOR's d3 look: the Supervisor shown on the person's chat screen kept the old pill
    assert "fitScreen(screen)" in g, "a chat screen always shows the chat in view, never another chat's composer"
    assert "screenForChat(c)" in _fn(js, "fitScreen")


def test_proto_d4_calm_surfaces():
    css, js = _style(), _script()
    block = _d4_css(css)
    flat = _css_rule(block, "%s .topbar" % D4_DESK) or ""
    assert "background: var(--app)" in flat
    for sel in (".side", ".rail", ".tabbar", ".subnav"):
        assert "background: var(--app)" in (_css_rule(block, "%s %s" % (D4_DESK, sel)) or ""), sel
    card = _css_rule(block, "%s .composer .box" % D4_DESK) or ""
    assert "box-shadow" in card, "the composer is the one raised card"
    assert "border-top: 0" in (_css_rule(block, "%s .composer" % D4_DESK) or "")
    assert "display: none" in (_css_rule(block, "%s .composer .kh" % D4_DESK) or ""), "the key hint moves under it"
    text = _page()
    for cid in ("sup-cq", "p-cq", "job-cq"):
        assert 'id="%s"' % cid in text, cid
    sq = _fn(js, "syncQuiet")
    assert "POLICIES" in sq and ".kh" in sq, "one quiet line: the mode, then the keys"
    assert "syncQuiet()" in _fn(js, "render")
    # the side bar: the project, Search, the places, the sections, then the account at the bottom
    side = _sidebar(text)
    order = [side.find(x) for x in ('id="top-proj"', 'data-act="palette"', 'class="nav-item"', 'id="side-secs"',
                                    'data-pop="account"', 'id="loop-switch"')]
    assert all(i >= 0 for i in order) and order == sorted(order), order


def test_proto_d4_d3_look_folds():
    """SUPERVISOR's look at d3: the phone picker's warning icon sits beside its words."""
    css = _style()
    body = _css_rule(css, ".mrow .mt small.ewarn") or ""
    assert "display: flex" in body and "align-items: center" in body


def test_d4_checkers_catch_bad_samples():
    block = '/* ===== part d4: a calmer desktop */\n.frame[data-form="desktop"] .a { x: 1; }\n.b { y: 2; }\n/* ===== end part d4 */'
    assert _unscoped_desktop(_d4_css(block)) == [".b"]
    assert _str_map("const K = { a: 'Ctrl+B', b: 'Alt' };\n", "K") == {"a": "Ctrl+B", "b": "Alt"}
    assert _bool_map("const D = { a: true, b: false };\n", "D") == {"a": True, "b": False}
    assert _str_list("const L = ['x', 'y'];\n", "L") == ["x", "y"]
    bar = '<header class="topbar"><button data-act="panel" data-panel="side"></button></header>'
    assert [e["attrs"]["data-panel"] for e in _toggles(_doc(_topbar(bar)))] == ["side"]


def test_proto_d4_hunted_cases():
    """Cases hunted beyond the list: a gone chat or file, a place with no room, typing, a sheet, two tools, no folder."""
    js = _script()
    assert "!chatById(to.chat)" in _fn(js, "navFwd"), "forward to a chat closed since: it says so, never a blank screen"
    assert "if (!f) {" in _fn(js, "pfRow"), "a file gone from the tree: it says so"
    tk = _fn(js, "togglePanelKey")
    assert "if (!panelAvailable(k)) { toast(panelWhy(k)); return; }" in tk, "a key for a panel with no room says why"
    assert "!S.folder" in _fn(js, "dockHtml") and "!S.folder" in _fn(js, "filesPanelHtml"), "no folder open"
    assert "if (!c) {" in _fn(js, "shareDone"), "sharing a chat closed while its menu was open"
    key = _fn(js, "d4Key")
    assert "isTyping(t)" in key, "Alt+Left in a text field moves the caret, never the page"
    assert "if (!mod || S.sheet) return;" in key, "a panel key never fires under an open sheet"
    assert "ev.defaultPrevented" in key, "an Esc another handler took is not taken twice"
    # part e3: side by side is gone (chats split into panes, which keep their room beside a panel)
    sp = _fn(js, "setPanel")
    assert "splitOn()" not in sp and "savePanels()" in sp
    assert "/^(panel|nav):/" in _fn(js, "paletteList"), "the phone's palette offers no desktop panel"
    menu = _fn(js, "chatMenuItems")
    assert "const loopItems = S.loopOn || S.form === 'phone';" in menu and "else if (loopItems) items.push({ act: 'link-pick'" in menu
    assert "S.fwd = [];" in _fn(js, "go") and "S.fwd.push(" in _fn(js, "back"), "a new step clears forward"


# ---------------------------------------------------------------- part e1: panes beside the chat, tabs by kind, the peek (E1-E7)
# The LA 2026-11-27 21:51-23:17: a file clicked in a chat opens as a tab in a pane beside it (up to three tabbed,
# resizable panes; the file tree its own pane); tabs and side-bar groups by kind with find and quick-switch (the word
# "Yours" gone); the hidden side bar and side panel peek out on hover; the side bar and every content pane resize by
# one edge component; the status side panel keeps one width. The phone opens a file as a full-height sheet.

E1_CSS_START = "/* ===== part e1: panes beside the chat"
E1_CSS_END = "/* ===== end part e1 */"
E_GROUPS = {"chats": "Chats", "cc": "Claude Code", "loop": "Loop", "files": "Files"}
E_SIDE_SECS = ("pinned", "chats", "cc", "loop", "files")
E_PEEK_SIDE = '.frame[data-form="desktop"][data-side="off"][data-peek="side"] .side'
E_PEEK_RAIL = '.frame[data-form="desktop"][data-rail="off"][data-peek="rail"] .rail'


def _e1_css(css=None):
    css = _style() if css is None else css
    a, b = css.find(E1_CSS_START), css.find(E1_CSS_END)
    assert 0 <= a < b, "the part e1 CSS block is missing"
    return css[a:b]


def _edges(js):
    """`const EDGE_W = { side: { def: 1, min: 0, max: 2 }, ... };` as {key: (def, min, max)}."""
    rows = re.findall(r"(\w+):\s*\{\s*def:\s*(\d+),\s*min:\s*(\d+),\s*max:\s*(\d+)\s*\}", _const(js, "EDGE_W"))
    return {k: (int(d), int(lo), int(hi)) for k, d, lo, hi in rows}


def _handler(js, event, needle):
    """The body of the `document.addEventListener('<event>', ...)` call whose text holds the needle."""
    for m in re.finditer(r"document\.addEventListener\('%s',\s*(.*?)\n\}\);" % event, js, re.S):
        if needle in m.group(1):
            return m.group(1)
    return ""


def test_proto_e_panes_no_storage():
    js = _script()
    assert _unwrapped_storage(js) == 0, "every storage use goes through the two wrapped helpers"
    # part e3 (E16) reverses the per-chat layouts: one layout for the window, under one storage key
    rl = _fn(js, "readLayout")
    assert "|| freshLayout()" in rl, "no storage: the chat column alone"
    assert re.search(r"try \{[^}]*JSON\.parse\(storeGet\('layout'\)", rl) and "catch" in rl, "torn JSON never throws"
    assert "storeSet('layout', JSON.stringify(" in _fn(js, "saveLayout")
    assert re.search(r"layout: readLayout\(\)", js), "the layout is read once, into the one state"
    assert "S.layout.panes.length" in _fn(js, "shownLayout"), "no pane: none shows"
    rp = _fn(js, "renderPanes")
    assert "box.hidden = !lay" in rp, "no layout: the pane box is hidden and the chat keeps the room"


def test_proto_e_layout_stale_entry():
    js = _script()
    cl = _fn(js, "cleanLayout")
    assert "Array.isArray(raw.panes)" in cl and ".slice(0, MAX_PANES)" in cl and ".filter(Boolean)" in cl
    cp = _fn(js, "cleanPane")
    assert "Array.isArray(p.tabs)" in cp and "tabKnown(" in cp, "a tab naming a gone file is dropped"
    assert "a.indexOf(t) === j" in cp, "a tab listed twice is kept once"
    assert "if (!tabs.length) return null;" in cp, "a pane left with no tabs is dropped; the rest are kept"
    assert "seen.includes(" in cl, "two panes stored with one id: the second is dropped"
    tk = _fn(js, "tabKnown")
    assert "t === 'term'" in tk and "fileByPath(" in tk
    # part e3: the one layout is checked again on every draw; a gone chat's tab goes (tabKnown reads chatById)
    assert "cleanLayout(S.layout, false)" in _fn(js, "liveLayout"), "checked again against today's files"
    assert "chatById(" in tk, "a tab of a chat that is gone is dropped"


def test_proto_e_many_tabs():
    js, css = _script(), _style()
    body = _css_rule(_e1_css(css), '.frame[data-form="desktop"] .wp-tabs') or ""
    assert "overflow-x: auto" in body, "20 tabs in one pane scroll"
    assert "scrollIntoView" in _fn(js, "renderPanes"), "the active tab stays in view"
    assert int(_const(js, "PANE_TABS_MAX")) >= 20
    assert ".slice(0, PANE_TABS_MAX)" in _fn(js, "cleanPane")


def test_proto_e_pane_limit():
    js = _script()
    assert int(_const(js, "MAX_PANES")) == 3, "up to three panes beside the chat"
    st = _fn(js, "splitTab")
    assert "lay.panes.length >= MAX_PANES" in st and "paneSay(" in st, "a fourth pane stays a tab, and says so"
    assert "paneFits(" in st, "a pane with no room stays a tab too"
    ps = _fn(js, "paneSay")
    assert "S.paneSaid[" in ps and "toast(" in ps and "announce(" in ps, "said once; after that, only to a screen reader"


def test_proto_e_chat_min_width():
    js, css = _script(), _style()
    n = int(_const(js, "CHAT_MIN_W"))
    assert 360 <= n <= 520, n
    eb = _fn(js, "edgeBounds")
    assert "mainW() - CHAT_MIN_W - others" in eb, "a pane's drag stops where the chat keeps its minimum"
    assert "S.deskW - rightW() - panesW() - CHAT_MIN_W" in eb, "the side bar's drag stops there too"
    assert "mainW() - CHAT_MIN_W" in _fn(js, "paneRoom")
    se = _fn(js, "setEdge")
    assert "Math.min(b.max, Math.max(b.min," in se, "every drag is held at its bounds"
    col = _css_rule(_e1_css(css), '.frame[data-form="desktop"] .chatcol') or ""
    assert "min-width: 0" in col and "flex: 1 1 0" in col


def test_proto_e_narrow_panes():
    js = _script()
    # part e3 (E16): each column's least width is colMin -- a chat's reading width, or the pane minimum
    cw = _fn(js, "colWidths")
    assert "paneRoom()" in cw and "colMin" in cw, "at 1024 px the panes shrink, never under their minimum"
    sl = _fn(js, "settleLayout")
    assert "colMin(c), 0) > room" in sl and "paneSay(" in sl, "panes with no room join the nearest, said"
    assert "settleLayout(" in _fn(js, "renderPanes")
    ph = _fn(js, "panesHtml")
    assert "panesTight(lay)" in ph and 'data-act="pane-max"' in ph, "no room at all: one fold that opens over the chat"
    assert "colMin(c)" in _fn(js, "panesTight")
    assert int(_const(js, "PANE_MIN_W")) >= 200


def test_proto_e_file_tab_focus():
    js = _script()
    # part e3 (E13): the one open rule replaces addTab; a file from the chat column still joins the right-hand pane
    at = _fn(js, "openKey")
    assert "const at = whereTab(key);" in at, "a file already open: its tab is focused, never a copy"
    assert "openInPane(" in _fn(js, "openFileLink"), "a file clicked in a chat opens beside it"
    assert "openKey(`f:${" in _fn(js, "openInPane")
    assert "lay.panes[lay.panes.length - 1]" in at, "a new file joins the right-hand pane; its other tabs stay"


def test_proto_e_layout_per_chat():
    js = _script()
    # part e3 (E16) reverses the per-chat layouts (the LA's ruling: one window layout); one writer remains
    sl = _fn(js, "setLayout")
    assert "S.layout = lay;" in sl and "saveLayout()" in sl
    assert "shownLayout()" in _fn(js, "renderPanes"), "the window's panes show on every chat"
    rest = js.replace(sl, "")
    for fn in ("liveLayout", "setSample", "readLayout"):
        rest = rest.replace(_fn(js, fn), "")
    assert not re.search(r"S\.layout\s*=(?!=)", rest), "one writer for the layout"
    assert "S.layouts" not in js


def test_proto_e_last_tab_closes_pane():
    js = _script()
    ct = _fn(js, "closePaneTab")
    assert "p.tabs = p.tabs.filter(" in ct
    assert "lay.panes = lay.panes.filter((x) => x.tabs.length)" in ct, "the last tab's pane goes"
    assert "setLayout(lay)" in ct, "its room goes back to the chat (part e3: the one layout)"
    assert "f.dataset.panes" in _fn(js, "renderPanes") or "dataset.panes" in _fn(js, "renderPanes")


def test_proto_e_path_relative():
    js, css = _script(), _style()
    body = _fn(js, "panePathHtml")
    assert re.search(r"<bdi>\$\{esc\(path\)\}</bdi>", body), "the shown path is the project-relative one"
    assert 'title="${esc(full)}"' in body and "rootPath()" in body, "the full path on hover"
    rule = _css_rule(_e1_css(css), '.frame[data-form="desktop"] .wp-path') or ""
    assert "direction: rtl" in rule and "text-overflow: ellipsis" in rule, "a long path is cut from the left"


def test_proto_e_one_toolbar():
    js, css = _script(), _style()
    ph = _fn(js, "paneHtml")
    assert ph.count('class="wp-bar"') == 1, "one toolbar per pane"
    bar = ph[ph.find('class="wp-bar"'):]
    for need in ("panePathHtml(", "PREVIEW_LANGS.includes(", 'data-act="pane-max"', 'data-pop="panemenu"', 'data-act="pane-close"'):
        assert need in bar, need
    assert _str_list(js, "PREVIEW_LANGS") == ["Markdown", "HTML"]
    assert "p.tabs.length < 2 ? ' hidden' : ''" in ph, "one tab: no tab row, the toolbar alone"
    for h in ("h1", "h2", "h3"):
        rule = _css_rule(css, ".wp-md %s" % h) or ""
        assert "overflow-wrap: break-word" in rule and "word-break: normal" in rule, "headings wrap at words: %s" % h
    body = _fn(js, "paneBodyHtml")
    assert 'sandbox=""' in body, "an HTML preview runs nothing"
    assert "mdPreviewHtml(" in body and "hlHtml(" in body


def test_proto_e_resize_keyboard():
    js = _script()
    eh = _fn(js, "edgeHtml")
    for need in ('role="separator"', 'tabindex="0"', "aria-valuenow=", "aria-valuemin=", "aria-valuemax=", "aria-orientation=", "aria-label="):
        assert need in eh, need
    ek = _fn(js, "edgeKey")
    for key in ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "EDGE_STEP"):
        assert key in ek, key
    assert "document.addEventListener('keydown', edgeKey)" in js
    assert "edgeHtml(`pane:${" in _fn(js, "panesHtml"), "every pane's line is the same edge"


def test_proto_e_tree_own_pane():
    js, text = _script(), _page()
    for name in ("paneHtml", "paneBodyHtml", "panesHtml"):
        body = _fn(js, name)
        assert "pfTree(" not in body and "filesPanelHtml(" not in body, "the tree is never inside a viewer: %s" % name
    assert js.count("filesPanelHtml(") == 2, "the tree draws in one place: its own pane"
    assert "openInPane(" in _fn(js, "pfRow"), "a file picked in the tree opens as a tab beside the chat"
    assert "edgeHtml('tree'" in _fn(js, "renderEdges"), "the tree pane resizes"
    assert 'data-act="term-pane"' in _fn(js, "dockHtml"), "the terminal moves to a pane"
    assert "termTabToggle()" in _fn(js, "togglePanelKey")
    assert "layoutHasTerm()" in _fn(js, "renderDock"), "one terminal: in a pane or at the bottom, never both"
    col = text[text.find('class="chatcol"'):]
    col = col[:col.find('id="wpanes"')]
    assert 'id="dock"' in col, "the bottom terminal sits under the chat, never squeezed under a file"


def test_proto_e_group_empty_hidden():
    js = _script()
    side = _fn(js, "sideSecsHtml")
    for k in ("chats", "cc", "files", "pinned"):
        assert "%s.length ? secHtml('%s'" % (k, k) in side, "an empty group is hidden: %s" % k
    rt = _fn(js, "renderTabs")
    assert "if (!list.length) return '';" in rt, "an empty tab group has no heading"
    sw = _fn(js, "switcherHtml")
    assert "if (!list.length) return '';" in sw


def test_proto_e_find_many():
    js = _script()
    pool = _fn(js, "findPool")
    assert "archivedList()" in pool and "S.files" in pool and "yourChats()" in pool, "every chat and file is found"
    assert int(_const(js, "BIG_ARCHIVE_SIZE")) == 200
    fl = _fn(js, "findList")
    assert "S.pinned" in fl and "S.recent" in fl and ".sort(" in fl, "pinned on top, then recent"
    assert "FIND_CAP" in _fn(js, "findHtml") and "keep typing" in _fn(js, "findHtml")
    assert 10 <= int(_const(js, "FIND_CAP")) <= 80
    inp = _handler(js, "input", "side-find")
    assert "S.find = t.value" in inp and "setHtml($('#side-secs')" in inp, "find narrows as typed, the box keeps focus"


def test_proto_e_find_none():
    js = _script()
    fh = _fn(js, "findHtml")
    assert "if (!hits.length)" in fh and "No chat or file matches" in fh


def test_proto_e_no_loop_group():
    js = _script()
    assert "S.loopOn ? secHtml('loop'" in _fn(js, "sideSecsHtml"), "Loop mode off: no Loop group"
    assert "S.loopOn ?" in _fn(js, "findPool"), "and find offers no worker chat"
    assert "S.loopOn" in _fn(js, "switcherHtml")
    assert _str_list(js, "TAB_GROUPS") == ["chats", "cc", "loop"]
    assert "S.loopOn ? workerChats()" in _fn(js, "tabsShown")


def test_proto_e_no_yours():
    text, js, css = _page(), _script(), _style()
    assert "Yours" not in text, "the word Yours is gone"
    assert not re.search(r"\byours\b", text, re.I), re.findall(r".{30}\byours\b.{20}", text, re.I)[:3]
    assert not re.search(r"\byour (own )?chats?\b", text, re.I), re.findall(r".{30}\byour (?:own )?chats?\b.{20}", text, re.I)[:3]
    assert "kind-your" not in text and "kind-worker" not in text, "the kind colours are named by group"
    assert not re.search(r"\bKINDS\b", js), "one table for the kinds: GROUPS"
    assert "never archived" in _fn(js, "newChat"), "a chat the person starts is still never archived"
    assert "never archived" in _const(js, "GROUPS")


def test_proto_e_group_names():
    js, css = _script(), _style()
    g = _const(js, "GROUPS")
    for k, name in E_GROUPS.items():
        assert re.search(r"%s:\s*\{\s*name:\s*'%s',\s*word:\s*'[^']+',\s*icon:\s*I\.\w+" % (k, name), g), k
    assert _str_list(js, "GROUP_ORDER") == list(E_GROUPS)
    assert _str_list(js, "SIDE_SECS") == list(E_SIDE_SECS)
    go = _fn(js, "groupOf")
    assert "c.kind === 'worker'" in go and "c.backend === 'cc'" in go
    tag = _fn(js, "kindTag")
    assert "GROUPS[" in tag and ".icon" in tag and ".word" in tag
    for tok in ("--kind-chat", "--kind-cc", "--kind-loop", "--kind-file"):
        for theme in ("dark", "light"):
            assert tok in _theme_tokens(css, theme), (tok, theme)
    for k in E_GROUPS:
        assert _css_rule(css, ".kind-%s" % k), k


def test_proto_e_quick_switch():
    js, text = _script(), _page()
    assert re.search(r"\(ev\.ctrlKey \|\| ev\.metaKey\) && \(ev\.key === 'k'", js) and "openPalette()" in js
    pal = _fn(js, "paletteList")
    assert "findList(" in pal and "kindTag(" in pal, "each row shows its kind's icon and word"
    assert "k === 'file'" in _fn(js, "runCommand")
    side = _sidebar(text)
    assert 'id="side-find"' in side and 'type="search"' in side, "the find box at the top of the side bar"
    assert re.search(r'data-act="palette"[^>]*aria-keyshortcuts="Control\+K"', side)
    assert "pushRecent(`chat:${" in _fn(js, "openChat"), "recent first"
    pr = _fn(js, "pushRecent")
    assert "RECENT_CAP" in pr and "unshift(" in pr


def test_proto_e_peek_delay():
    js = _script()
    n = int(_const(js, "PEEK_OPEN_MS"))
    assert 100 <= n <= 250, n
    pe = _fn(js, "peekEnter")
    assert "setTimeout(() => showPeek(k), PEEK_OPEN_MS)" in pe, "a pointer passing by does not flash it"
    assert not re.search(r"(?<!=> )showPeek\(", pe), "never shown at once"
    pl = _fn(js, "peekLeave")
    assert "if (S.peek !== k) { clearTimeout(PEEK.t); return; }" in pl, "leaving before it opened: it never opens"


def test_proto_e_peek_grace():
    js = _script()
    n = int(_const(js, "PEEK_CLOSE_MS"))
    assert 200 <= n <= 450, n
    assert "setTimeout(() => hidePeek(false), PEEK_CLOSE_MS)" in _fn(js, "peekLeave")
    pe = _fn(js, "peekEnter")
    assert "clearTimeout(PEEK.t);" in pe and "if (S.peek === k) return;" in pe, "back within the grace: it stays"


def test_proto_e_peek_menu_holds():
    js = _script()
    held = _fn(js, "peekHeld")
    for need in ("S.drag", "S.pop", "S.popAnchor", ".contains(", "document.activeElement", "S.peekIn", "S.renaming"):
        assert need in held, need
    hp = _fn(js, "hidePeek")
    assert "if (!force && peekHeld())" in hp and "setTimeout(() => hidePeek(false), PEEK_CLOSE_MS)" in hp, \
        "held: it waits until the menu, the rename or the drag ends"


def test_proto_e_peek_no_reflow():
    js, css = _script(), _style()
    block = _e1_css(css)
    side = _css_rule(block, E_PEEK_SIDE) or ""
    assert "position: absolute" in side and "box-shadow" in side, "it floats over the chat"
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", block, flags=re.S)):
        if "data-peek" in sel:
            assert "grid-template" not in body and "--side-w" not in body and "--right-w" not in body, sel
    af = _fn(js, "applyFrame")
    assert "f.dataset.peek = S.peek || 'off'" in af and "f.dataset.side = S.panels.side ? 'on' : 'off'" in af
    rm = css[css.find("@media (prefers-reduced-motion: reduce)"):]
    rm = rm[:rm.find("\n}\n")]
    assert "[data-peek]" in rm and "animation: none" in rm, "reduced motion: shown without the slide"


def test_proto_e_peek_keyboard():
    js = _script()
    key = _fn(js, "d4Key")
    esc_part = key[key.find("'Escape'"):]
    assert "S.peek && !S.pop && !S.sheet" in esc_part and "hidePeek(true)" in esc_part, "Esc closes it"
    assert "#tb-${" in esc_part or "peekButton(" in esc_part, "focus goes back to its button"
    assert "peekLeave(" in _handler(js, "focusout", "peek"), "focus leaving lets it close; focus inside keeps it"
    assert "document.activeElement" in _fn(js, "peekHeld")


def test_proto_e_peek_click_pins():
    js = _script()
    tk = _fn(js, "togglePanelKey")
    assert "S.peek = null;" in tk and "setPanel(k, open)" in tk, "a click on the button pins it, through the one writer"
    assert "storeSet('peek'" not in js and "peek" not in _str_list(js, "PANELS"), "the pin is kept; the peek never is"


def test_proto_e_peek_side_panel():
    js, css, text = _script(), _style(), _page()
    pk = _fn(js, "peekable")
    assert "k === 'rail'" in pk and "!rightView()" in pk and "S.loopOn" in pk
    zone = _fn(js, "peekZone")
    assert "#tb-rail" in zone and "#peek-r" in zone and "#tb-side" in zone and "#peek-l" in zone
    assert "S.peek === 'rail'" in _fn(js, "renderRail"), "the side panel draws while it peeks"
    rail = _css_rule(_e1_css(css), E_PEEK_RAIL) or ""
    assert "position: absolute" in rail and "width: var(--rail-w)" in rail
    els = _doc()
    for sid in ("peek-l", "peek-r"):
        e = [x for x in els if x["attrs"].get("id") == sid]
        assert e and e[0]["attrs"].get("aria-hidden") == "true" and "desk-only" in e[0]["attrs"].get("class", ""), sid


def test_proto_e_phone_no_peek():
    js, css = _script(), _style()
    pk = _fn(js, "peekable")
    assert "S.form !== 'desktop'" in pk and "S.touch" in pk, "the phone and touch screens keep tap"
    over = _handler(js, "pointerover", "peekZone")
    assert "ev.pointerType === 'touch'" in over
    assert _unscoped_desktop(_e1_css(css)) == [], "every part e1 desktop rule is desktop-only"


def test_proto_e_width_no_storage():
    js, css = _script(), _style()
    rw = _fn(js, "readWidths")
    assert re.search(r"try \{[^}]*JSON\.parse\(storeGet\('widths'\)", rw) and "catch" in rw
    assert "EDGE_W.side.def" in rw or "EDGE_W[k].def" in rw, "no storage: the default widths"
    assert re.search(r"widths: readWidths\(\)", js)
    e = _edges(js)
    assert e["side"][0] == 232, "the side bar's default is d4's width"
    base = _css_rule(css, '.frame[data-form="desktop"]') or ""
    assert "--side-w: var(--side-open, 232px)" in base and "--right-w: var(--right-open, 300px)" in base


def test_proto_e_width_bad_stored():
    js = _script()
    cw = _fn(js, "cleanWidth")
    assert "typeof v === 'number'" in cw and "Number.isFinite(v)" in cw and ": def" in cw, "not a number: the default"
    rw = _fn(js, "readWidths")
    assert "Array.isArray(saved)" in rw and "typeof saved !== 'object'" in rw
    assert "cleanWidth(saved[k]" in rw
    assert "cleanWidth(p.w" in _fn(js, "cleanPane"), "a pane's stored width is checked the same way"


def test_proto_e_width_bounds():
    js = _script()
    for k, (d, lo, hi) in _edges(js).items():
        assert lo < d < hi, k
    eb = _fn(js, "edgeBounds")
    for key in ("'side'", "'tree'", "'dock'", "'pane:'", "'stack:'"):
        assert key in eb, key
    down = _handler(js, "pointerdown", ".sizer")
    assert "setEdge(key, w0 + sign * d, false)" in down, "a drag moves by the pointer and stops at the bound"


def test_proto_e_width_window_shrinks():
    js = _script()
    sw = _fn(js, "sideShownW")
    assert "S.deskW - rightW() - CHAT_MIN_W" in sw and "S.widths.side" in sw
    assert "S.widths.side =" not in sw, "the stored width waits; only what shows is clamped"
    af = _fn(js, "applyFrame")
    assert "--side-open" in af and "sideShownW()" in af and "--right-open" in af
    rest = js.replace(_fn(js, "setEdge"), "")
    assert not re.search(r"S\.widths\.\w+\s*=(?!=)|S\.widths\[[^\]]+\]\s*=(?!=)", rest), "one writer for the widths"


def test_proto_e_width_kept():
    js = _script()
    assert "storeSet('widths', JSON.stringify(S.widths))" in _fn(js, "saveWidths")
    se = _fn(js, "saveEdge")
    assert "saveWidths()" in se and "saveLayout()" in se
    down = _handler(js, "pointerdown", ".sizer")
    up = down[down.find("const up"):]
    assert "saveEdge(key)" in up, "the width is kept when the drag ends"
    move = down[down.find("const move"):down.find("const up")]
    assert "saveEdge" not in move and "storeSet" not in move, "nothing is saved mid-drag"


def test_proto_e_edge_highlight():
    css = _style()
    block = _e1_css(css)
    base = _css_rule(block, '.frame[data-form="desktop"] .sizer') or ""
    assert "cursor: col-resize" in base
    assert "cursor: row-resize" in (_css_rule(block, '.frame[data-form="desktop"] .sizer[data-axis="y"]') or "")
    for state in (":hover::after", "[data-drag]::after", ":focus-visible::after"):
        rule = _css_rule(block, '.frame[data-form="desktop"] .sizer%s' % state) or ""
        assert "var(--accent)" in rule, state


def test_proto_e_edge_reset():
    js = _script()
    dbl = _handler(js, "dblclick", ".sizer")
    assert "setEdge(key, edgeDefault(key), true)" in dbl, "double-click puts the width back"
    ed = _fn(js, "edgeDefault")
    assert "EDGE_W[key].def" in ed and "PANE_DEFAULT_W" in ed


def test_proto_e_edge_keyboard():
    js = _script()
    n = int(_const(js, "EDGE_STEP"))
    assert 8 <= n <= 32, n
    ek = _fn(js, "edgeKey")
    assert "b.min" in ek and "b.max" in ek, "Home and End go to the bounds"
    assert re.search(r"setEdge\(key, [^;]*, true\)", ek), "a key step is kept"
    assert "aria-valuenow" in _fn(js, "edgeLive"), "the edge says its width as it moves"


def test_proto_e_one_edge_component():
    js, text = _script(), _page()
    assert text.count('class="sizer') == 1 and 'class="sizer' in _fn(js, "edgeHtml"), "one edge component"
    downs = [m for m in re.findall(r"closest\('\.sizer'\)", js)]
    assert len(downs) == 3, "one drag, one double-click and one key handler for every edge"
    for key in ("edgeHtml('side'", "edgeHtml('tree'"):
        assert key in _fn(js, "renderEdges"), key
    assert "edgeHtml('dock'" in _fn(js, "dockHtml")
    assert "edgeHtml(`stack:${" in _fn(js, "panesHtml")


def test_proto_e_status_panel_fixed():
    js = _script()
    assert int(_const(js, "RAIL_W")) == 300, "the status side panel keeps one width"
    re_ = _fn(js, "renderEdges")
    assert "v === 'files' || v === 'changes'" in re_, "the tree and the changes resize; the status panel does not"
    assert "'rail'" not in _fn(js, "edgeBounds") and "rail" not in _edges(js)
    assert "RAIL_W" in _fn(js, "rightW")


def test_proto_e_phone_file_sheet():
    """E7: one pane at a time on the phone; a file opens as a full-height sheet with back to the chat and a strip."""
    js, css = _script(), _style()
    assert "'file'" in _const(js, "SHEET_VIEWS") and "sv-file" in _static_ids()
    o = _fn(js, "openFileLink")
    assert "openFileSheet(" in o and "S.form === 'phone'" in o
    fs = _fn(js, "fileSheetHtml")
    assert "Back to the chat" in fs and 'data-act="psheet-tab"' in fs and "paneBodyHtml(" in fs
    ph = _css_rule(css, '.frame[data-form="phone"] .sheet[data-view="file"]') or ""
    assert "top: 0" in ph and "max-height: none" in ph, "full height over the chat"
    sw = _fn(js, "renderSheet")
    assert "sw-find" in sw and "findHtml(" in sw, "find and quick-switch live in the phone's chats list"


def test_e1_checkers_catch_bad_samples():
    block = '/* ===== part e1: panes beside the chat */\n.a { x: 1; }\n/* ===== end part e1 */'
    assert _e1_css(block).startswith(E1_CSS_START)
    assert _edges("const EDGE_W = { side: { def: 2, min: 1, max: 3 } };\n") == {"side": (2, 1, 3)}
    js = "document.addEventListener('input', (ev) => {\n  a();\n});\ndocument.addEventListener('input', (ev) => {\n  b(); side-find\n});\n"
    assert "b();" in _handler(js, "input", "side-find") and _handler(js, "click", "x") == ""


# ---------------------------------------------------------------- part e2: the context wheel, the revert rule, the cache line
# Plan: Part e, e2 (E8-E12) and the e2 rows of the part e Inputs table. Every view of the wheel reads one source:
# each sample chat in CTX_CHATS carries its context profile and its route fields; the edge cases are Demo-bar
# states (CTX_DEMOS) over that one source. The e2 code sits between two markers so the "never a model name" check
# reads only the e2 functions.

E2_CSS_START = "/* ===== part e2: the context wheel"
E2_CSS_END = "/* ===== end part e2 */"
E2_JS_START = "/* ===== part e2 js: the context wheel"
E2_JS_END = "/* ===== end part e2 js */"
E2_CATS = ("system", "tools", "agents", "rules", "skills", "messages", "files")
E2_ROUTES = ("plan", "api", "local", "cc")
E2_DEMOS = ("cc", "bounds", "cross", "warn90", "full", "smaller", "notyet", "both", "noreport", "override",
            "api", "local", "nocalls", "nocache", "excused", "twomiss")


def _e2_css(css=None):
    css = _style() if css is None else css
    a, b = css.find(E2_CSS_START), css.find(E2_CSS_END)
    assert 0 <= a < b, "the part e2 CSS block is missing"
    return css[a:b]


def _e2_js(js=None):
    js = _script() if js is None else js
    a, b = js.find(E2_JS_START), js.find(E2_JS_END)
    assert 0 <= a < b, "the part e2 JS block is missing"
    return js[a:b]


def _e2_chats(js):
    """`const CTX_CHATS = { id: { route: 'plan', reports: true, caches: true, ... }, ... };` as {id: row}."""
    rows = {}
    for ln in _const(js, "CTX_CHATS").splitlines():
        m = re.match(r"\s*'?([\w-]+)'?:\s*\{\s*route:\s*'(\w+)',\s*reports:\s*(true|false),\s*caches:\s*(true|false)", ln)
        if m:
            rows[m.group(1)] = {"route": m.group(2), "reports": m.group(3) == "true",
                                "caches": m.group(4) == "true", "line": ln}
    return rows


def _e2_demos(js):
    return re.findall(r"\{\s*id:\s*'(\w+)',\s*label:\s*'([^']+)',\s*chat:\s*'([\w:-]+)'", _list_literal(js, "CTX_DEMOS"))


def _e2_functions(block):
    """(name, body) of every top-level function inside the e2 block."""
    return re.findall(r"\nfunction (\w+)\([^)]*\)\s*\{(.*?)\n\}", block, re.S)


def _model_names(js):
    names = set(re.findall(r"name:\s*'([^']+)'", _list_literal(js, "MODELS")))
    ids = set(re.findall(r"\{\s*id:\s*'([\w.-]+)',\s*prov:", _list_literal(js, "MODELS")))
    return {n for n in names | ids if len(n) > 3}


def test_proto_e2_breakdown():
    """E8 (a): one thin stacked bar plus a row per category: swatch, name, size, percent; never colour alone."""
    js = _script()
    cats = _const(js, "CTX_CATS")
    for k in E2_CATS:
        row = re.search(r"\{\s*k:\s*'%s',\s*name:\s*'([^']+)',\s*sw:\s*'--[\w-]+',\s*cache:\s*(true|false),"
                        r"\s*line:\s*'([^']+)',\s*shrink:\s*'([^']+)'" % k, cats)
        assert row, "category %s needs a name, a swatch, its cache flag, what it is and how to shrink it" % k
    bd = _fn(js, "ctxBreakdownHtml")
    assert 'class="ctx-bar"' in bd and 'role="img"' in bd and "% used" in bd, "one bar with a text equivalent"
    assert "fmtTok(used)" in bd and "fmtTok(set.size)" in bd, "used / total under the bar"
    assert 'class="ctx-sw"' in bd and "pctOf(" in bd, "each row: swatch, size and percent"
    assert "CTX_CATS.map(" in bd, "every row comes from the one category list"
    chats = _e2_chats(js)
    assert len(chats) >= 5
    for k, r in chats.items():
        for cat in E2_CATS:
            assert re.search(r"\b%s:\s*\d+" % cat, r["line"]), "chat %s has no size for %s" % (k, cat)


def test_proto_e2_breakdown_rows():
    """The 23:13 picture, read for intent: reserve and free space as rows, on-demand tools not counted yet,
    expandable per-tool and per-agent lists, N until auto-compact beside Compact now, a hover line per row."""
    js, css = _script(), _style()
    bd = _fn(js, "ctxBreakdownHtml")
    assert "Auto-compact reserve" in bd and "Free space" in bd
    assert "Not counted yet" in bd and "x.ondemand" in bd, "tools loaded on demand are listed, not counted"
    assert "<details" in bd and "x.tools" in bd and "x.agents" in bd, "each tool and each agent under its row"
    # part e4 (E19): "N until auto-compact" became a progress bar labelled "N left before auto-compact"
    assert "left before auto-compact" in bd and 'data-act="ctx-compact"' in bd, "N left before auto-compact beside Compact now"
    assert 'class="ctx-hint"' in bd and "c.line" in bd and "c.shrink" in bd, "what it is and how to shrink it"
    hint = _css_rule(_e2_css(css), ".ctx-row:focus-within .ctx-hint") or ""
    assert "display: block" in hint, "the hover line shows on hover and on keyboard focus"
    assert 'tabindex="0"' in bd, "a row takes focus, so the hover line is reachable by keyboard"
    for k, r in _e2_chats(js).items():
        assert "ondemand: [" in r["line"] and "agents: [" in r["line"], k
        assert re.search(r"\btools:\s*(\[|[A-Z_]+\b)", r["line"]), "chat %s lists its tools (a literal or a shared list)" % k


def test_proto_e2_wheel_ring():
    """E8: a small ring beside the composer's quiet line fills as the context fills; a screen reader hears it."""
    js, css = _script(), _style()
    rh = _fn(js, "ctxRingHtml")
    assert 'aria-label="Context ${p}% full' in rh, "the ring has a text label: Context 62% full"
    assert 'data-pop="ctx"' in rh and "stroke-dasharray" in rh, "a popover: a second click on the ring closes it"
    assert "title=" in rh, "the percent on hover"
    assert "p >= CTX_WARN * 100" in rh and "I.warn" in rh, "near full: a glyph, not colour alone"
    sr = _fn(js, "syncRings")
    assert ".cq" in sr and "cq-w" in sr, "desktop: in the quiet line under the box"
    assert "syncRings()" in _fn(js, "render")
    assert "cq-w" in _fn(js, "syncQuiet"), "the quiet line keeps its words in their own span"
    assert "compaction.wheel" in sr, "Settings, Compaction, Context wheel off hides it"
    e2 = _e2_css(css)
    assert "prefers-reduced-motion" in e2, "the ring's fill does not animate with reduced motion"
    assert ".cring:focus-visible" in e2


def test_proto_e2_use_not_reported():
    """A route that cannot report use says "Not reported", never 0."""
    js = _script()
    uh = _fn(js, "ctxUseHtml")
    a, b = uh.find("if (!x.reports)"), uh.find("x.use.five")
    assert 0 <= a < b, "the not-reported branch comes before any use number"
    branch = uh[a:uh.find("\n", a)]
    assert "Not reported" in branch and "return" in branch
    assert "0%" not in uh and "|| 0" not in uh, "a missing number is never shown as nothing used"
    assert "reports: false" in _list_literal(js, "CTX_DEMOS")


def test_proto_e2_chat_full():
    """Both off at 100%: the turn stops cleanly with three plain choices, never a crash."""
    js = _script()
    nt = _fn(js, "ctxNotices")
    assert "pct >= 1" in nt and "!set.auto && !set.refresh" in nt
    for act in ('data-act="ctx-compact"', 'data-act="ctx-fresh"', 'data-act="ctx-raise"'):
        assert act in nt, act
    assert "The chat is full" in nt
    full = _fn(js, "ctxFullRefusal")
    assert "ctxPct(" in full and "The chat is full" in full and "stays in the box" in full
    assert "ctxFullRefusal(c)" in _fn(js, "noModelRefusal"), "a send at the limit is refused, the words kept"
    for name in ("ctx-compact", "ctx-fresh", "ctx-raise"):
        assert re.search(r"'%s':\s*\(" % name, js), "ACTS has %s" % name


def test_proto_e2_warn_90():
    js = _script()
    assert float(_const(js, "CTX_WARN")) == 0.9
    nt = _fn(js, "ctxNotices")
    assert "pct >= CTX_WARN" in nt and "90%" in nt and "both off" in nt


def test_proto_e2_size_bounds():
    """The size bar never goes past the model's maximum nor below what the system prompt, tools and rules need."""
    js = _script()
    bo = _fn(js, "ctxBounds")
    assert "x.max" in bo and "ctxFixed(x)" in bo and "x.reserve" in bo
    fx = _fn(js, "ctxFixed")
    for cat in ("system", "tools", "agents", "rules", "skills"):
        assert "'%s'" % cat in fx, cat
    st = _fn(js, "ctxSettle")
    assert "Math.min(b.hi, Math.max(b.lo," in st, "the size is held between its floor and the model's maximum"
    sh = _fn(js, "ctxSettingsHtml")
    assert 'type="range"' in sh and 'min="${b.lo}"' in sh and 'max="${b.hi}"' in sh
    assert 'class="ctx-mark' in sh and "needed" in sh and "model max" in sh, "the floor and the ceiling on the bar"
    assert "x.big" in sh, "a large-window option that bills differently says so beside the bar"
    assert any("big: {" in r["line"] for r in _e2_chats(js).values())


def test_proto_e2_floor_below_compact():
    """The self-refresh floor always stays below the auto-compact point; when the bars cross the other moves, said."""
    js = _script()
    st = _fn(js, "ctxSettle")
    assert "s.floor > ctxCompactAt(x, s) - CTX_GAP" in st, "a crossing is caught"
    assert "moved === 'floor'" in st and "moved === 'size'" in st, "the other bar moves"
    assert re.search(r"s\.floor = Math\.min\(s\.floor, ctxCompactAt\(x, s\) - CTX_GAP\)", st), \
        "after the move the floor is never past the compact point"
    assert "said" in st
    assert "s.size - x.reserve" in _fn(js, "ctxCompactAt")
    assert int(_const(js, "CTX_GAP")) > 0
    assert "ctxSettle(" in _fn(js, "ctxSet"), "every change goes through the one settle step"


def test_proto_e2_refresh_not_yet():
    js = _script()
    nt = _fn(js, "ctxNotices")
    assert "x.ask < set.floor" in nt and "Not yet" in nt and "fmtTok(set.floor)" in nt
    assert "notyet" in [d[0] for d in _e2_demos(js)]


def test_proto_e2_one_at_a_time():
    """Claude Code's own compaction and our refresh both due: one lock; one waits, then checks again."""
    js = _script()
    nt = _fn(js, "ctxNotices")
    assert "x.due" in nt and "waits" in nt and "checks again" in nt
    assert "x.route === 'cc'" in nt, "the Claude Code chat names Claude Code's own compaction"


def test_proto_e2_override_per_chat():
    """Two chats on one model share its setting; a chat's own override wins for that chat only."""
    js = _script()
    so = _fn(js, "ctxSetOf")
    assert "S.ctxChat[id]" in so and "S.ctxModel[key]" in so and "ctxModelKey(id)" in so and "own:" in so
    assert "ctxChat:" in js and "ctxModel:" in js, "the two scopes live in the one state"
    sh = _fn(js, "ctxSettingsHtml")
    assert 'data-act="ctx-scope"' in sh and "For this chat" in sh and "All chats on this model" in sh
    assert "ctxSharers(" in sh, "it says which other chats share the model's setting"
    assert re.search(r"S\.ctxChat\[id\] = Object\.assign\(", _fn(js, "ctxSet")), "a chat-scope change writes the chat only"
    assert "override" in [d[0] for d in _e2_demos(js)]


def test_proto_e2_smaller_window():
    js = _script()
    nt = _fn(js, "ctxNotices")
    assert "x.pending" in nt and "used > x.pending.window" in nt
    assert 'data-act="ctx-compact-switch"' in nt and 'data-act="ctx-stay"' in nt
    assert "Compact first" in nt and "Stay on" in nt, "a plain choice, never a silent cut"


def test_proto_e2_use_by_route():
    """Use by route: a subscription plan shows 5-hour and weekly, an API key the spend, a local model nothing."""
    js = _script()
    routes = {r["route"] for r in _e2_chats(js).values()} | set(
        re.findall(r"route:\s*'(\w+)'", _list_literal(js, "CTX_DEMOS")))
    assert set(E2_ROUTES) <= routes, routes
    uh = _fn(js, "ctxUseHtml")
    assert "x.route === 'local'" in uh and "context only" in uh
    assert "x.route === 'api'" in uh and "fmtSpend(x.spend)" in uh
    assert "5-hour" in uh and "Weekly" in uh
    names = _model_names(js)
    assert names, "the model list is readable"
    for fname, body in _e2_functions(_e2_js(js)):
        for n in names:
            assert n not in body, "%s() reads a model name (%s); read the route fields" % (fname, n)


def test_proto_e2_cc_read_only():
    """A Claude Code chat: what Claude Code does not take from us is read-only, set in Claude Code; ours still works."""
    js = _script()
    sh = _fn(js, "ctxSettingsHtml")
    assert "const cc = x.route === 'cc';" in sh
    assert "Set in Claude Code" in sh and "ctxRoRow(" in sh
    ro = _fn(js, "ctxRoRow")
    assert 'type="range"' not in ro and 'role="switch"' not in ro, "a read-only row is never a dead control"
    assert "works here too" in sh, "our own self-refresh still works there"
    st = _fn(js, "ctxSet")
    assert "x.route === 'cc' && (k === 'auto' || k === 'size')" in st, "never written for a Claude Code chat"


def test_proto_e2_next_turn():
    js = _script()
    assert "From the next turn" in _fn(js, "ctxSet")
    assert "From the next turn" in _fn(js, "ctxSettingsHtml"), "the settings say when a change applies"


def test_proto_e2_phone_sheet():
    """E11: the ring sits by the phone composer; its panel opens as a sheet with the same three parts."""
    js, css = _script(), _style()
    assert "'ctx'" in _const(js, "SHEET_VIEWS") and "sv-ctx" in _static_ids()
    op = _fn(js, "openPop")
    assert "kind === 'ctx'" in op and "openSheet('ctx')" in op
    rs = _fn(js, "renderSheet")
    assert "S.sheet === 'ctx'" in rs and "ctxPanelHtml(" in rs
    sr = _fn(js, "syncRings")
    assert ".cmic" in sr and "S.form === 'phone'" in sr, "phone: in the composer row, beside the mic"
    tap = _css_rule(_e2_css(css), '.frame[data-form="phone"] .cring') or ""
    assert "var(--tap)" in tap, "a 44 px target on the phone"
    ph = _fn(js, "ctxPanelHtml")
    for part in ("ctxBreakdownHtml(", "ctxSettingsHtml(", "ctxUseHtml(", "cacheLineHtml("):
        assert part in ph, part


def test_proto_e2_demo_states():
    """E9: each edge case and cache case is a Demo-bar state over the one source, never a hand-drawn screen."""
    js = _script()
    demos = _e2_demos(js)
    ids = [d[0] for d in demos]
    for k in E2_DEMOS:
        assert k in ids, "Demo state %s is missing" % k
    known = set(_e2_chats(js))
    for did, label, chat in demos:
        assert chat in known, "demo %s names a chat with no context profile (%s)" % (did, chat)
    sel = [e for e in _doc() if e["attrs"].get("id") == "ctx-demo"]
    assert sel and sel[0]["tag"] == "select" and 'for="ctx-demo"' in _page()
    assert "ctxDemo(" in _handler(js, "change", "ctx-demo")
    cd = _fn(js, "ctxOf")
    assert "S.ctxDemo" in cd and "d.patch" in cd and "CTX_SAFE" in cd, "an unknown chat gets the safe floor, never a crash"


def test_proto_e2_revert_normal():
    """E10: a normal chat's per-turn menu offers undo of the chat and its files."""
    js = _script()
    tm = _fn(js, "turnMenuHtml")
    a = tm.find("if (undoKind(c) === 'files')")
    assert a >= 0
    files = tm[a:tm.find("} else {", a)]
    assert 'data-act="turn-undo"' in files and "turnFiles(" in files
    ud = _fn(js, "undoTurn")
    assert "undoKind(c) !== 'files'" in ud, "the file undo refuses a loop chat even if called"
    assert "toast(" in ud and "S.pturns[c.id] = keep" in ud, "with Undo"


def test_proto_e2_revert_loop_commits():
    """A loop chat offers no file undo; in its place "Undo through the commit history", linking its commits."""
    js = _script()
    uk = _fn(js, "undoKind")
    assert "c.kind === 'worker' || !!c.seat" in uk and "'commits'" in uk
    tm = _fn(js, "turnMenuHtml")
    a = tm.find("} else {")
    assert a >= 0
    loop = tm[a:tm.find("\n  }", a)]
    assert "turn-undo" not in loop, "no file undo in a loop chat"
    assert "Undo through the commit history" in loop and 'data-go="changes"' in loop


def test_proto_e2_rewind_both():
    js = _script()
    tm = _fn(js, "turnMenuHtml")
    a = tm.find("if (undoKind(c) === 'files')")
    assert a >= 0 and 'data-act="turn-rewind"' in tm[:a], "rewind comes before the two branches, so both kinds have it"
    for fname in ("pTurnHtml", "supTurn", "entryHtml"):
        assert "turnBtn(" in _fn(js, fname), "%s has the per-turn menu" % fname
    assert "kind === 'turnmenu'" in _fn(js, "popHtml")
    assert "ctxCut(" in _fn(js, "supTurns") and "ctxCut(" in _fn(js, "jobEntries")


def test_proto_e2_cache_no_calls():
    js = _script()
    cs = _fn(js, "cacheStat")
    assert "if (!calls.length) return { state: 'nocalls'" in cs
    cl = _fn(js, "cacheLineHtml")
    a = cl.find("st.state === 'nocalls'")
    assert a >= 0 and "No calls yet" in cl[a:cl.find("\n", a)]
    assert "0%" not in cl


def test_proto_e2_cache_route_none():
    js = _script()
    cs = _fn(js, "cacheStat")
    a, b = cs.find("if (!x.caches) return { state: 'none'"), cs.find("if (!calls.length)")
    assert 0 <= a < b, "a route that does not cache: no rate, no warning"
    assert "warn: false" in cs[a:cs.find("\n", a)]
    assert "does not cache" in _fn(js, "cacheLineHtml")


def test_proto_e2_cache_excused():
    js = _script()
    ex = _list_literal(js, "CACHE_EXCUSED")
    for k in ("first", "idle", "switch"):
        assert "'%s'" % k in ex, k
    cs = _fn(js, "cacheStat")
    assert "CACHE_EXCUSED.includes(" in cs and "excused" in cs
    assert "excused" in _fn(js, "cacheLineHtml").lower()


def test_proto_e2_cache_per_chat():
    js = _script()
    calls = {k: re.search(r"calls:\s*\[(.*?)\]", r["line"]).group(1)
             for k, r in _e2_chats(js).items() if "calls: [" in r["line"]}
    assert len(set(calls.values())) >= 2, "two chats carry their own call results"
    assert "ctxOf(id)" in _fn(js, "cacheLineHtml")


def test_proto_e2_cache_two_misses_warn():
    """Two unexcused misses in a row: a plain warning on the chat itself, "Why?" opens the panel at the cache line."""
    js = _script()
    cs = _fn(js, "cacheStat")
    assert "streak" in cs and "warn: streak >= 2" in cs
    nt = _fn(js, "ctxNotices")
    assert "st.warn" in nt and 'data-act="ctx-why"' in nt and "Why?" in nt
    why = re.search(r"'ctx-why':\s*\((.*?)\n", js)
    assert why and "S.ctxFocus = 'cache'" in why.group(1), "Why? opens the panel at the cache line"
    assert 'id="ctx-cache"' in _fn(js, "cacheLineHtml")
    assert "twomiss" in [d[0] for d in _e2_demos(js)]


def test_proto_e2_cache_line():
    js = _script()
    why = _const(js, "CACHE_WHY")
    for k in ("prefix", "min", "none", "idle", "first", "switch"):
        assert re.search(r"\b%s:\s*'" % k, why), k
    assert "changed" in why and "minimum" in why and "idle" in why
    cl = _fn(js, "cacheLineHtml")
    assert "read from the cache" in cl and "Last miss" in cl and "cacheWhy(" in cl
    assert "part" in _fn(js, "cacheWhy"), "a changed prefix names which part"


def test_proto_e2_cache_rows_marked():
    js = _script()
    bd = _fn(js, "ctxBreakdownHtml")
    assert "st.lastHit && c.cache" in bd and "Cached" in bd and "I.done" in bd, "icon + word, never colour alone"


def test_proto_e2_cache_by_route():
    js = _script()
    for fname in ("cacheStat", "cacheLineHtml"):
        body = _fn(js, fname)
        for n in _model_names(js):
            assert n not in body, "%s() reads a model name (%s)" % (fname, n)
    assert "x.caches" in _fn(js, "cacheStat") and "x.calls" in _fn(js, "cacheStat")
    assert "caches: false" in _list_literal(js, "CTX_DEMOS") or any(
        not r["caches"] for r in _e2_chats(js).values())


def test_e2_checkers_catch_bad_samples():
    block = "/* ===== part e2: the context wheel */\n.a { x: 1; }\n/* ===== end part e2 */"
    assert _e2_css(block).startswith(E2_CSS_START)
    js = "const CTX_CHATS = {\n  a: { route: 'plan', reports: false, caches: true, x: 1 },\n  b: { nope: 1 },\n};\n"
    rows = _e2_chats(js)
    assert set(rows) == {"a"} and rows["a"]["reports"] is False
    jsb = "/* ===== part e2 js: the context wheel */\nfunction f() {\n  return 1;\n}\n/* ===== end part e2 js */"
    assert _e2_functions(_e2_js(jsb)) == [("f", "\n  return 1;")]
    demos = "const CTX_DEMOS = [\n  { id: 'cc', label: 'A Claude Code chat', chat: 'cc1', patch: {} },\n];\n"
    assert _e2_demos(demos) == [("cc", "A Claude Code chat", "cc1")]


# ---------------------------------------------------------------- part e3: chats as tabs where you are (E13-E16)
# The LA 2026-11-28 00:56 (NOTES): every chat and window is a tab in the pane the person is in, or focuses its
# existing tab; tabs drag and drop; the tab bar scrolls instead of hiding tabs behind "N more"; every pane resizes.

E3_CSS_START = "/* ===== part e3: chats as tabs"
E3_CSS_END = "/* ===== end part e3 */"
E3_JS_START = "/* ===== part e3 js: chats as tabs"
E3_JS_END = "/* ===== end part e3 js */"


def _e3_css(css=None):
    css = _style() if css is None else css
    a, b = css.find(E3_CSS_START), css.find(E3_CSS_END)
    assert 0 <= a < b, "the part e3 CSS block is missing"
    return css[a:b]


def _e3_js(js=None):
    js = _script() if js is None else js
    a, b = js.find(E3_JS_START), js.find(E3_JS_END)
    assert 0 <= a < b, "the part e3 JS block is missing"
    return js[a:b]


def _e3_act(js, name):
    """The body of an ACTS entry `'name': (t, ev) => ...,` (one line)."""
    m = re.search(r"'?%s'?:\s*\(([^)]*)\)\s*=>\s*(.*?),\n" % re.escape(name), js)
    assert m, "the %s action is missing" % name
    return m.group(2)


def test_proto_e3_no_storage():
    js = _script()
    assert _unwrapped_storage(js) == 0, "every storage use goes through the two wrapped helpers"
    rl = _fn(js, "readLayout")
    assert re.search(r"try \{[^}]*JSON\.parse\(storeGet\('layout'\)", rl) and "catch" in rl, "torn JSON never throws"
    assert "|| freshLayout()" in rl, "storage blocked or empty: one pane, the chat column with its tabs"
    fl = _fn(js, "freshLayout")
    assert "DEFAULT_TABS" in fl and "panes: []" in fl and "focus: 'main'" in fl
    assert "storeSet('layout', JSON.stringify(S.layout))" in _fn(js, "saveLayout")
    assert re.search(r"layout: readLayout\(\)", js), "the layout is read once, into the one state"
    assert "tabs: DEFAULT_TABS" not in js and "S.tabs" not in js, "no second store of tabs beside the layout"


def test_proto_e3_layout_gone_chat():
    js = _script()
    tk = _fn(js, "tabKnown")
    assert "t.startsWith('c:')" in tk and "chatById(" in tk, "a stored tab naming a gone chat is dropped"
    cl = _fn(js, "cleanLayout")
    assert "const taken = [];" in cl and "cleanMain(raw.main, shapeOnly, taken)" in cl
    cp = _fn(js, "cleanPane")
    assert "!taken.includes(t)" in cp, "one tab per chat in the whole window: a second copy in storage is dropped"
    cm = _fn(js, "cleanMain")
    assert "tabKnown(t, shapeOnly)" in cm and "freshLayout().main" in cm, "the chat column keeps its other tabs"
    live = _fn(js, "liveLayout")
    assert "cleanLayout(S.layout, false)" in live, "checked again against today's chats and files"
    assert "liveLayout()" in _fn(js, "render")


def test_proto_e3_many_tabs_scroll():
    js, css, els = _script(), _style(), _doc()
    strip = [e for e in els if e["attrs"].get("id") == "tabstrip"]
    assert strip and "tstrip" in strip[0]["attrs"].get("class", "").split() and strip[0]["attrs"].get("data-strip") == "main"
    rule = _css_rule(_e3_css(css), '.frame[data-form="desktop"] .tstrip') or ""
    assert "overflow-x: auto" in rule, "50 tabs in a pane: the strip scrolls"
    wheel = _handler(js, "wheel", ".tstrip")
    assert "scrollLeft +=" in wheel and "ev.deltaY" in wheel and "passive: false" in js, "a mouse wheel scrolls it sideways"
    rt = _fn(js, "renderTabs")
    assert "keepInView(" in rt, "the active tab stays in view"
    assert "scrollIntoView" in _fn(js, "keepInView")
    assert int(_const(js, "PANE_TABS_MAX")) >= 50
    lst = [e for e in els if e["attrs"].get("id") == "tab-list"]
    assert lst and lst[0]["attrs"].get("data-pop") == "tablist" and lst[0]["attrs"].get("aria-label")
    assert 'data-pop="tablist"' in _fn(js, "paneHtml"), "each pane has its list button"
    tl = _fn(js, "tabListHtml")
    assert 'id="tl-q"' in tl and "stripKeys(" in tl, "every tab of the pane, with type-to-filter"
    rows = _fn(js, "tabListRows")
    assert "GROUPS[" in rows and "keyGroup(" in rows, "grouped by kind"
    assert "No tab matches" in rows


def test_proto_e3_no_more_cap():
    js, text = _script(), _page()
    for gone in ("MAX_VISIBLE_TABS", "tabsOverflow", "moreTabsHtml", "S.tabFit", "fitTabs", "moretabs", "tmore\""):
        assert gone not in js, "the cap and its menu are gone: %s" % gone
    assert not re.search(r"\$\{[^}]*\} more", _fn(js, "renderTabs")), "no 'N more' button"
    assert "class=\"tmore\"" not in text
    assert "tablist" in _fn(js, "popHtml")


def test_proto_e3_split_min_width():
    js = _script()
    cm = _fn(js, "colMin")
    assert "CHAT_MIN_W" in cm and "PANE_MIN_W" in cm and "keyChat(" in cm, "a pane showing a chat keeps its reading width"
    pf = _fn(js, "paneFits")
    assert "colMin(" in pf and "paneRoom()" in pf
    st = _fn(js, "splitTab")
    assert "paneFits(lay, key)" in st, "a split is measured with the tab it would hold"
    assert "paneSay('squeeze'" in st and "insertTab(" in st, "a split that would squeeze a chat opens as a tab, said once"


def test_proto_e3_drop_same_place():
    js = _script()
    mt = _fn(js, "moveTab")
    assert "if (from === to" in mt and "at === i || at === i + 1" in mt and "return false;" in mt, \
        "a drop on its own place changes nothing"
    assert "stripKeys(to)" in mt


def test_proto_e3_open_focuses_existing():
    js = _script()
    ot = _fn(js, "openKey")
    m = re.search(r"const at = whereTab\(key\);\s*if \(at\) \{(.*?)\n  \}", ot, re.S)
    assert m, "openKey first looks for the tab anywhere"
    assert "revealTab(at, key)" in m.group(1) and "return;" in m.group(1), "an existing tab is focused, never copied"
    wt = _fn(js, "whereTab")
    assert "lay.main.tabs.includes(key)" in wt and "lay.panes.find(" in wt and "tabsShown()" in wt
    oc = _fn(js, "openChat")
    assert "openKey(chatKey(id), how)" in oc
    assert re.search(r"if \(!GO\.inner && S\.form === 'desktop'", _fn(js, "go")), "a job card or link opens by the same rule"
    assert "openKey(k)" in _fn(js, "go")


def test_proto_e3_archived_tab_closes():
    js = _script()
    ar = _fn(js, "archiveChat")
    assert "dropChatTab(id)" in ar and "its tab closed" in ar, "a chat archived while open closes its tab, said"
    dt = _fn(js, "dropChatTab")
    assert "whereTab(" in dt and "revealTab('main'" in dt and "go('nochat')" in dt


def test_proto_e3_drag_esc():
    js = _script()
    block = _e3_js(js)
    cd = _fn(js, "cancelDrag")
    assert "moveTab(" not in cd and "dropTab(" not in cd, "Esc puts the tab back: nothing was moved yet"
    assert "clearTabDrop()" in cd and "announce(" in cd
    dm = _fn(js, "dragMove")
    assert "moveTab(" not in dm, "while it moves, the drag only shows where it would land"
    key = _handler(js, "keydown", "TD.on")
    assert "'Escape'" in key and "cancelDrag()" in key and "stopPropagation" in key
    up = _handler(js, "pointerup", "TD")
    assert "dropTab(" in up, "the move happens only on the drop"
    assert "pointercancel" in block


def test_proto_e3_last_tab_closes_pane():
    js = _script()
    tt = _fn(js, "takeTab")
    assert "lay.panes = lay.panes.filter((x) => x.tabs.length)" in tt, "a pane left with no tab by a move closes"
    assert "takeTab(lay, key)" in _fn(js, "moveTab")
    ct = _fn(js, "closePaneTab")
    assert "lay.panes = lay.panes.filter((x) => x.tabs.length)" in ct, "the last tab closed: the pane closes"


def test_proto_e3_open_in_focused_pane():
    js, css = _script(), _style()
    ot = _fn(js, "openKey")
    assert "let to = focusedPane();" in ot, "a new tab opens in the pane the person is in"
    assert "p.tabs[p.tabs.indexOf(p.on) + 1]" in ot, "just right of its active tab"
    fp = _fn(js, "focusedPane")
    assert "S.layout.focus" in fp and "'main'" in fp
    focus = _handler(js, "focusin", "setFocus(")
    assert "#wpanes .wpane" in focus and ".chatcol" in focus, "the focused pane is the last one clicked or typed in"
    assert "setFocus(" in _handler(js, "pointerdown", "setFocus(")
    nc = _fn(js, "newChat")
    assert "openChat(c.id)" in nc
    mark = _e3_css(css)
    assert "[data-focus]" in mark and "--accent" in mark, "the focused pane is marked on its active tab"
    assert "data-focus" in _fn(js, "markFocus")


def test_proto_e3_ctrl_click_split():
    js = _script()
    oc = _e3_act(js, "open-chat")
    assert "ev.ctrlKey || ev.metaKey" in oc and "'pane'" in oc, "Ctrl+click opens it in a new pane"
    aux = _handler(js, "auxclick", "button")
    assert "ev.button !== 1" in aux and "'pane'" in aux and "closeKey(" in aux, \
        "a middle-click opens a chat in a new pane, and closes a tab"
    ot = _fn(js, "openKey")
    assert "how === 'pane'" in ot and "splitTab(" in ot
    fo = _e3_act(js, "find-open")
    assert "ev.ctrlKey" in fo, "find and Ctrl+K honour Ctrl+click too"


def test_proto_e3_strip_design():
    js, css = _script(), _style()
    e3 = _e3_css(css)
    assert re.search(r'\.tstrip\[data-fade~="l"\]', e3) and re.search(r'\.tstrip\[data-fade~="r"\]', e3), \
        "a fade at an edge shows more tabs are there"
    assert "mask-image" in e3
    base = _css_rule(e3, '.frame[data-form="desktop"] .tstrip') or ""
    hover = _css_rule(e3, '.frame[data-form="desktop"] .tstrip:hover') or ""
    assert "scrollbar-width: none" in base and "scrollbar-width: thin" in hover, "a thin scrollbar on hover only"
    tab = _css_rule(e3, '.frame[data-form="desktop"] .ctab') or ""
    m = re.search(r"min-width:\s*(\d+)px", tab)
    assert m and int(m.group(1)) >= 80, "a tab keeps a minimum width"
    wt = _css_rule(e3, '.frame[data-form="desktop"] .wp-tab') or ""
    assert re.search(r"min-width:\s*\d+px", wt)
    assert 'title="${esc(c.title)}"' in _fn(js, "tabHtml"), "the full title on hover"
    sf = _fn(js, "syncFades")
    assert "scrollLeft" in sf and "scrollWidth" in sf and "dataset.fade" in sf


def test_proto_e3_tab_keys():
    js = _script()
    tk = _fn(js, "tabKey")
    assert "k === 'Tab'" in tk and "cycleRecent(" in tk, "Ctrl+Tab and Ctrl+Shift+Tab: most recent order"
    assert "'PageUp'" in tk and "'PageDown'" in tk and "stepTab(" in tk, "Ctrl+PageUp and PageDown: strip order"
    assert "k === 'w' || k === 'W'" in tk and "closeKey(" in tk, "Ctrl+W closes"
    assert "ev.altKey" in tk, "the preview's twins, since a browser keeps those keys"
    assert "nudgeTab(" in tk, "Ctrl+Shift+PageUp and PageDown move the tab"
    assert "'F10'" in tk and "'ContextMenu'" in tk and "openPop('tabmenu'" in tk, "the tab's menu from the keyboard"
    assert "document.addEventListener('keydown', tabKey)" in js
    cr = _fn(js, "cycleRecent")
    assert ".mru" in cr


def test_proto_e3_tab_menu_twin():
    js = _script()
    tm = _fn(js, "tabMenuHtml")
    for need in ("Move left", "Move right", "Move to ", "Split right", "Split down"):
        assert need in tm, need
    for act in ("tab-move", "tab-move-to", "tab-split", "tab-x"):
        assert "'%s'" % act in tm or 'data-act="%s"' % act in tm, act
    assert "moveTab(" in _e3_act(js, "tab-move-to") and "moveTab(" in _e3_act(js, "tab-split")
    assert "nudgeTab(" in _e3_act(js, "tab-move")
    assert "moveTab(" in _fn(js, "nudgeTab"), "every move goes through the one move function"
    menu = _handler(js, "contextmenu", "tabKey")
    assert "openPop('tabmenu'" in menu, "a right-click on a tab opens its menu"
    assert "tabmenu" in _fn(js, "popHtml")
    assert "tabPress(" in _handler(js, "pointerdown", "dataset.tabKey"), "a touch press-and-hold opens the menu"


def test_proto_e3_chat_pane_resize():
    js = _script()
    eb = _fn(js, "edgeBounds")
    assert "fit(colMin(" in eb and "mainW() - CHAT_MIN_W - others" in eb, "a chat pane drags down to its reading width"
    cw = _fn(js, "colWidths")
    assert "colMin" in cw and "paneRoom()" in cw
    ph = _fn(js, "paneHtml")
    assert "paneChatHtml(" in ph, "a chat shows in a pane like any other tab"
    pc = _fn(js, "paneChatHtml")
    # part e4 (E18): the pane's reduced composer became the one composer, copied from the chat column's
    assert "composerHtml(c, p.id)" in pc and "wp-chat" in pc
    assert "ta.dataset.pchat = c.id" in _fn(js, "composerHtml"), "the pane's box keeps its draft per chat"
    assert "edgeHtml(`pane:${" in _fn(js, "panesHtml"), "the one edge component resizes it"


def test_proto_e3_close_focus_recent():
    js = _script()
    ct = _fn(js, "closePaneTab")
    assert "p.mru" in ct, "closing the active tab shows the pane's most recent one"
    cl = _fn(js, "closeTab")
    assert "m.mru.find(" in cl and "'nochat'" in cl
    tm = _fn(js, "touchMru")
    assert ".mru = [key].concat(" in tm
    assert "touchMru(" in _fn(js, "revealTab")


def test_proto_e3_split_right():
    js, text, els = _script(), _page(), _doc()
    btn = [e for e in els if e["attrs"].get("id") == "split-btn"]
    assert btn and "Split right" in btn[0]["text"] and btn[0]["attrs"].get("data-act") == "split"
    assert "Side by side" not in text and "Open side by side" not in js, "the old name is gone; the split stays"
    assert "splitRight()" in _e3_act(js, "split")
    sr = _fn(js, "splitRight")
    assert "moveTab(key, pid, null, 'right')" in sr and "focusedPane()" in sr
    for gone in ("renderSplit", "toggleSplit", "splitOn(", "S.split", "split-pane"):
        assert gone not in js, gone


def test_proto_e3_phone_unchanged():
    js, css = _script(), _style()
    oc = _fn(js, "openChat")
    m = re.search(r"if \(S\.form === 'phone'\) \{(.*?)\n  \}", oc, re.S)
    assert m and "goChat(c)" in m.group(1) and "openKey(" not in m.group(1), "the phone shows one chat; no tab moves"
    assert "S.form !== 'desktop'" in _handler(js, "pointerdown", "dataset.tabKey"), "no drag on the phone"
    assert "S.form !== 'desktop'" in _fn(js, "tabKey")
    assert re.search(r'\.frame\[data-form="phone"\] \.wpanes', css), "the phone has no panes"
    assert "openChats()" in _fn(js, "switcherHtml"), "the phone's chats list holds every open chat, wherever its tab is"


def test_e3_checkers_catch_bad_samples():
    css = "/* ===== part e3: chats as tabs */\n.a { x: 1; }\n/* ===== end part e3 */"
    assert _e3_css(css).startswith(E3_CSS_START)
    js = "/* ===== part e3 js: chats as tabs */\nfunction f() {\n}\n/* ===== end part e3 js */"
    assert _e3_js(js).startswith(E3_JS_START)
    acts = "const A = {\n  'x-y': (t, ev) => go(t, ev),\n  split: () => go(),\n};\n"
    assert _e3_act(acts, "x-y") == "go(t, ev)" and _e3_act(acts, "split") == "go()"
    for bad in (lambda: _e3_act(acts, "nope"), lambda: _e3_js("no block here")):
        try:
            bad()
        except AssertionError:
            continue
        raise AssertionError("a checker passed a sample it should refuse")


# ---------------------------------------------------------------- part e4: drag a chat to a side, the whole composer in every pane, the meters (E17-E19)
# The LA 2026-11-28 13:42 (NOTES): a chat dragged from the side bar, quick-switch or the tab list goes into e3's drop
# zones (the chat column gets a left and a right zone too) and moves, never copies; a chat pane carries the whole
# composer and the chat's menu; the context panel's rows become meters and "N until auto-compact" a progress bar.

E4_CSS_START = "/* ===== part e4: drag a chat"
E4_CSS_END = "/* ===== end part e4 */"
E4_JS_START = "/* ===== part e4 js: drag a chat"
E4_JS_END = "/* ===== end part e4 js */"


def _e4_css(css=None):
    css = _style() if css is None else css
    a, b = css.find(E4_CSS_START), css.find(E4_CSS_END)
    assert 0 <= a < b, "the part e4 CSS block is missing"
    return css[a:b]


def _e4_js(js=None):
    js = _script() if js is None else js
    a, b = js.find(E4_JS_START), js.find(E4_JS_END)
    assert 0 <= a < b, "the part e4 JS block is missing"
    return js[a:b]


def _e4_rules(css, needle):
    """Every rule in a CSS block whose selector holds the needle."""
    flat = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(s.strip(), body) for s, body in re.findall(r"([^{}]+)\{([^{}]*)\}", flat) if needle in s]


def test_proto_e4_drag_gone_chat():
    """A row dragged whose chat was archived meanwhile: nothing opens, and it is said."""
    js = _script()
    dk = _fn(js, "dropKey")
    m = re.search(r"if \(id && \(!c \|\| isArchived\(c\)\)\) \{([^}]*)\}", dk)
    assert m and "toast(" in m.group(1) and "return false;" in m.group(1), "a chat gone meanwhile: nothing opens, said"
    a, b = dk.find("isArchived(c)"), dk.find("const at = whereTab(key);")
    assert 0 <= a < b, "the check comes before anything opens or moves"
    assert "dropKey(key, d)" in _fn(js, "dropTab"), "every drop ends in the one drop"
    assert "c.old" in dk and "openChat(c.id)" in dk, "an older sample chat says what a click on it says"


def test_proto_e4_drag_from_sidebar():
    """A 100-chat side bar: every chat row drags, with no cap and no second drag path."""
    js = _script()
    da = _fn(js, "dragAttr")
    assert 'data-drag-key="' in da
    assert "${dragAttr(chatKey(c.id))}" in _fn(js, "sideChatRow"), "every side-bar chat row drags"
    assert "${dragAttr(chatKey(s.chat))}" in _fn(js, "seatRow"), "a seat's chat row drags"
    assert _fn(js, "findHtml").count("${dragAttr(findDragKey(it.key))}") == 2, "find, in the side bar and the sheet"
    assert "${dragAttr(findDragKey(it.key))}" in _fn(js, "paletteList"), "the quick-switch's chat rows drag"
    assert "${dragAttr(k)}" in _fn(js, "tabListRows"), "the tab list's rows drag"
    assert "chatKey(" in _fn(js, "findDragKey") and "'chat:'" in _fn(js, "findDragKey")
    down = _handler(js, "pointerdown", "dataset.tabKey")
    assert "[data-drag-key]" in down and "dataset.dragKey" in down and "tabPress(" in down, "one press starts both"
    tp = _fn(js, "tabPress")
    assert "TD.row = " in tp and "whereTab(TD.key)" in tp, "a row's chat is found wherever its tab is"
    assert "row: false" in _const(js, "TD")


def test_proto_e4_meter_zero():
    """A 0% category: its meter is empty, never hidden."""
    js, css = _script(), _style()
    bd = _fn(js, "ctxBreakdownHtml")
    assert re.search(r"\$\{ctxMeterHtml\(n, total, 'cat', ", bd), "every category row draws its meter, a 0% one too"
    mh = _fn(js, "ctxMeterHtml")
    for bad in ("if (!v", "if (!n", "v ? ", "n ? ", "!v)", "!n)"):
        assert bad not in mh, "0 is a value: an empty meter, never hidden (%s)" % bad
    assert 'role="img"' in mh and "aria-label=" in mh, "each meter has a text equivalent"
    e4 = _e4_css(css)
    track = _css_rule(e4, ".ctx-m") or ""
    assert "box-shadow" in track and "display: none" not in track, "an empty meter still shows its track"
    assert "min-width" not in (_css_rule(e4, ".ctx-m i") or ""), "an empty meter never looks part full"


def test_proto_e4_drag_squeeze_tab():
    """A drop that would squeeze a chat under its reading width opens it as a tab, said once."""
    js = _script()
    dm = _fn(js, "dragMove")
    assert "squeezed = true" in dm and "paneFits(" in dm and "MAX_PANES" in dm, "a split with no room shades as a tab"
    assert "Opens here as a tab" in dm, "the zone says what the drop will do"
    assert "squeezed }" in dm, "the drop carries it"
    dk = _fn(js, "dropKey")
    assert "d.squeezed" in dk and "paneSay('squeeze'" in dk, "said once"
    sl = _fn(js, "splitMainLeft")
    assert "paneSay('squeeze'" in sl and "paneFits(lay, key, other)" in sl and "MAX_PANES" in sl
    assert "hold || key" in _fn(js, "paneFits"), "measured with the tab the new pane would hold"


def test_proto_e4_narrow_pane_composer():
    """A pane under 420 px: the chip shows the model's short name, and nothing is dropped."""
    js, css = _script(), _style()
    assert int(_const(js, "PANE_NARROW_W")) == 420
    sync = _fn(js, "paneComposerSync")
    assert "PANE_NARROW_W" in sync and "'data-narrow'" in sync
    sp = _fn(js, "syncPills")
    assert "[data-narrow]" in sp and "chipShort(id)" in sp, "under 420 px the chip shows the model's short name"
    assert "chipLabel(id)" in sp, "the full name stays in its label"
    assert "shortModel(" in _fn(js, "chipShort")
    narrow = _e4_rules(_e4_css(css), "data-narrow")
    assert narrow, "the narrow pane has its own rules"
    assert any("flex-wrap: wrap" in body for _s, body in narrow), "the row wraps rather than cutting a control"
    for sel, body in narrow:
        assert "display: none" not in body and "visibility: hidden" not in body, "nothing is dropped: %s" % sel


def test_proto_e4_drag_moves_not_copies():
    """A chat already open somewhere, dragged to a side: it moves; there is never a second copy."""
    js = _script()
    dk = _fn(js, "dropKey")
    assert "insertTab(" not in dk, "a drop never places a tab itself: the one move or the one open does"
    branch = re.search(r"if \(at\) ok = (.*?);\n", dk)
    assert branch and branch.group(1).count("moveTab(key, d.pane") == 2, "an open chat goes through the one move"
    assert "takeTab(lay, key)" in _fn(js, "moveTab"), "the move takes the tab out of where it was"
    assert "takeTab(lay, key)" in _fn(js, "splitMainLeft")
    assert "const at = whereTab(key);" in _fn(js, "openKey"), "a chat not dragged but clicked is shown where it is"


def test_proto_e4_drag_is_click():
    """A drag let go over where it began is a click."""
    js = _script()
    dt = _fn(js, "dropTab")
    assert "dragBack(ev)" in dt and "endDrag(back)" in dt and "if (back || !d || !key) return;" in dt
    db = _fn(js, "dragBack")
    assert "TD.el.contains(" in db and "isConnected" in db
    assert "if (TD.on && !click)" in _fn(js, "endDrag"), "the press's own click goes through"
    assert "dropTab(ev)" in _handler(js, "pointerup", "TD")


def test_proto_e4_pane_composer_own_chat():
    """Two panes on one model: each chip, ring and button acts for its own chat."""
    js = _script()
    ch = _fn(js, "composerHtml")
    assert "el.dataset.chat = c.id" in ch and "root.dataset.chat = c.id" in ch, "each control names its own chat"
    assert "m.dataset.chat" in _fn(js, "syncPills")
    assert "pane.dataset.chat" in _fn(js, "composerChat"), "each pane's ring reads its own chat"
    assert "closest('#wpanes .wp-chat')" in _fn(js, "paneComposerAt")
    for fn in ("pAct", "composerAct", "takeBack", "stopJob", "resumeJob", "sendSup"):
        assert "paneComposerAt(from)" in _fn(js, fn), fn
    for act, call in (("p-send", "pAct('send', t)"), ("p-steer", "pAct('steer', t)"), ("p-queue", "pAct('queue', t)"),
                      ("send-job", "composerAct('send', t)"), ("steer", "composerAct('steer', t)"),
                      ("queue", "composerAct('queue', t)"), ("stop", "stopJob(t)"), ("resume", "resumeJob(t)"),
                      ("send-sup", "sendSup(t)")):
        assert call in _e3_act(js, act), act
    assert "paneComposerAt(t)" in _e3_act(js, "p-stop")
    ps = _fn(js, "paneComposerSync")
    assert "pBoxSync(c, comp)" in ps and "renderComposer(j, comp)" in ps
    assert "pBoxSync(c, $('#screen-pchat .composer'))" in _fn(js, "renderPchat"), "the chat column and a pane share one sync"
    assert "paneEnter(ev, t)" in js and "composerKind(" in _fn(js, "paneEnter")


def test_proto_e4_drag_esc():
    """Esc mid-drag of a row: nothing opens or moves."""
    js = _script()
    cd = _fn(js, "cancelDrag")
    assert "dropKey(" not in cd and "moveTab(" not in cd
    dm = _fn(js, "dragMove")
    for bad in ("dropKey(", "openKey(", "splitTab(", "moveTab("):
        assert bad not in dm, "a drag only shows where it would land: %s" % bad
    st = _fn(js, "startDrag")
    assert "hidePeek(true)" in st and "closeSheet(false)" in st, "the quick-switch or the peek steps aside"
    assert "if (TD.on) return;" in _fn(js, "peekEnter"), "a drag past the side bar's edge does not open the peek"
    assert "cancelDrag()" in _handler(js, "keydown", "TD.on")


def test_proto_e4_chat_column_zones():
    """The chat column has a left and a right zone, like any pane."""
    js = _script()
    dm = _fn(js, "dragMove")
    assert "r.width / 2" not in dm, "the chat column's half-split is gone"
    assert "side = 'left'" in dm and "side = 'right'" in dm and "pid !== 'main' && y > " in dm
    assert "mainLeftOther(" in dm
    st = _fn(js, "splitTab")
    assert "if (near === 'main' && side === 'left') return splitMainLeft(key);" in st
    sl = _fn(js, "splitMainLeft")
    assert "lay.panes.splice(0, 0, n)" in sl and "m.on = key" in sl, "the chat shows in the column, the other moves right"
    assert "activeKey('main')" in _fn(js, "mainLeftOther")


def test_proto_e4_row_menu_twin():
    """The row's menu: Open to the right and Open to the left, the keyboard twin of the drag."""
    js = _script()
    si = _fn(js, "sideItems")
    for need in ("Open to the right", "Open to the left", "side: 'right'", "side: 'left'", "'side-open'"):
        assert need in si, need
    menu = _fn(js, "chatMenuItems")
    assert menu.count("sideItems(c)") == 2, "a worker chat and a chat you started"
    assert "Open in a pane on the right" not in js
    assert "data-side=" in _fn(js, "chatMenuRowsHtml")
    assert "openSide(" in _e3_act(js, "side-open")
    os_ = _fn(js, "openSide")
    assert "dropKey(" in os_ and "focusedPane()" in os_, "the menu ends in the one drop"
    assert "openPop('chatmenu'" in _handler(_e4_js(js), "contextmenu", "dragKey"), "a right-click on a row opens its menu"
    keys = _handler(_e4_js(js), "keydown", "dragKey")
    assert "'F10'" in keys and "'ContextMenu'" in keys and "openPop('chatmenu'" in keys
    head = _fn(js, "paneChatHeadHtml")
    assert 'data-pop="chatmenu"' in head and "statusChipHtml(" in head, "the pane's head opens the chat's menu"
    worker_part = menu[menu.find("if (c.kind === 'worker') {"):menu.find("return items;")]
    assert "'close-tab'" in worker_part and "'archive'" in worker_part
    assert "'rename-ask'" in menu, "rename, archive and close from the pane's head"
    assert "renameFormHtml(c)" in _fn(js, "chatMenuHtml") and "renameFormHtml(c)" in _fn(js, "phoneChatItemsHtml")


def test_proto_e4_pane_full_composer():
    """The pane's composer is the one composer: model chip, ring, attach, mode word, Send and Stop."""
    js, text = _script(), _page()
    pc = _fn(js, "paneChatHtml")
    assert "composerHtml(c, p.id)" in pc, "the pane's composer is the one composer"
    assert "<textarea" not in pc and "cbtn" not in pc and "mchip" not in pc, "never a reduced copy"
    assert "composerSources()" in _const(js, "COMPOSER_SRC")
    cs = _fn(js, "composerSources")
    for sel in ("#screen-pchat .composer", "#screen-chat .composer", "#screen-job .composer"):
        assert sel in cs, sel
    ch = _fn(js, "composerHtml")
    assert "COMPOSER_SRC[composerKind(c)]" in ch
    assert "querySelectorAll('[id]')" in ch and "${pid}-" in ch, "each pane's ids are its own"
    assert ".remove()" not in ch and "removeChild" not in ch, "nothing is taken out of the copy"
    for sec, need in (("screen-pchat", ('class="mchip"', 'class="att-row"', 'class="cq"', 'data-act="p-send"', 'data-act="p-stop"')),
                      ("screen-chat", ('class="mchip"', 'class="att-row"', 'class="cq"', 'data-act="send-sup"')),
                      ("screen-job", ('class="mchip ro"', 'class="cq"', 'data-act="send-job"', 'data-act="stop"'))):
        m = re.search(r'<section class="screen" id="%s"(.*?)</section>' % sec, text, re.S)
        comp = m.group(1)[m.group(1).find('<div class="composer">'):] if m else ""
        for n in need:
            assert n in comp, "%s: %s" % (sec, n)
    assert "pane-send" not in js, "the reduced pane composer is gone"
    assert "paneComposerSync(" in _fn(js, "fillPaneChats")


def test_proto_e4_row_meters():
    """Each row of "What fills the context" has its meter in one aligned column; the reserve hatched, free an outline."""
    js, css = _script(), _style()
    bd = _fn(js, "ctxBreakdownHtml")
    assert "ctxMeterHtml(reserve, total, 'res'" in bd and "ctxMeterHtml(free, total, 'free'" in bd
    assert 'class="ctx-v"' in bd and 'class="ctx-p"' in bd, "the numbers stay"
    e4 = _e4_css(css)
    assert "repeating-linear-gradient" in (_css_rule(e4, ".ctx-m.res i") or ""), "the reserve's meter is hatched"
    free = _css_rule(e4, ".ctx-m.free i") or ""
    assert "background: transparent" in free and "box-shadow" in free, "free space is an outline"
    row = _css_rule(e4, ".ctx-row") or ""
    m = re.search(r"grid-template-columns:\s*([^;]+);", row)
    assert m and len(re.findall(r"minmax\([^)]*\)|[\w.%-]+", m.group(1))) >= 6, \
        "one column each: swatch, name, mark, meter, size, percent"
    for sel, col in ((".ctx-row > .ctx-m", "4"), (".ctx-row > .ctx-v", "5"), (".ctx-row > .ctx-p", "6")):
        assert re.search(r"grid-column:\s*%s\b" % col, _css_rule(e4, sel) or ""), sel
    assert _css_rule(e4, '.frame[data-form="phone"] .ctx-row'), "the phone sheet keeps the column, narrower"


def test_proto_e4_compact_progress():
    """N left before auto-compact: a labelled progress bar with a tick at the auto-compact point, beside Compact now."""
    js, css = _script(), _style()
    bd = _fn(js, "ctxBreakdownHtml")
    assert "left before auto-compact" in bd and "until auto-compact" not in bd
    for need in ('role="progressbar"', "aria-valuemin=", "aria-valuemax=", "aria-valuenow=", "aria-valuetext=", "aria-labelledby="):
        assert need in bd, need
    assert re.search(r'role="progressbar"[^`]*\$\{tick\}</span>', bd), "the tick sits on the bar"
    m = re.search(r"const tick = (.*?);\n", bd)
    assert m and "ctx-tick" in m.group(1) and "at / total" in m.group(1) and "set.auto" in m.group(1) and "!cc" in m.group(1)
    assert re.search(r'<div class="ctx-cnow">.*data-act="ctx-compact"', bd), "beside Compact now"
    tick = _css_rule(_e4_css(css), ".ctx-tick") or ""
    assert "position: absolute" in tick


def test_proto_e4_meter_not_reported():
    """A route that cannot report use shows no bar and says "Not reported"."""
    js = _script()
    mh = _fn(js, "ctxMeterHtml")
    m = re.search(r"if \(!ctxKnown\(n\)\) return ([^;]*);", mh)
    assert m and "Not reported" in m.group(1) and "<i" not in m.group(1) and "role=" not in m.group(1)
    assert "Number.isFinite(" in _fn(js, "ctxKnown")
    uh = _fn(js, "ctxUseHtml")
    a = uh.find("if (!x.reports)")
    line = uh[a:uh.find("\n", a)]
    assert a >= 0 and "Not reported" in line and "ctxMeterHtml(" not in line, "no bar where nothing is reported"
    assert "ctxMeterHtml(v, 100, 'use'" in uh and "ctxKnown(v)" in uh, "the use bars are the same meter"


def test_proto_e4_phone():
    """The phone sheet shows the meters; the phone has no split and no row drag."""
    js, css = _script(), _style()
    assert "ctxBreakdownHtml(" in _fn(js, "ctxPanelHtml") and "openSheet('ctx')" in _fn(js, "openPop")
    assert "S.form !== 'desktop'" in _handler(js, "pointerdown", "dataset.tabKey"), "no drag on the phone"
    menu = _fn(js, "chatMenuItems")
    assert len(re.findall(r"S\.form === 'desktop'[^\n]*sideItems\(c\)", menu)) == 2, "no split on the phone"
    assert "S.form === 'desktop'" in _handler(_e4_js(js), "contextmenu", "dragKey")
    assert "S.form !== 'desktop'" in _handler(_e4_js(js), "keydown", "dragKey")
    assert re.search(r'\.frame\[data-form="phone"\] \.wpanes', css)
    e4 = _e4_css(css)
    assert "prefers-reduced-motion" in e4
    for sel, _body in _e4_rules(e4, "data-narrow"):
        assert sel.startswith('.frame[data-form="desktop"]'), sel


def test_e4_checkers_catch_bad_samples():
    css = "/* ===== part e4: drag a chat */\n.a { x: 1; }\n.b[data-narrow] .c { y: 2; }\n/* ===== end part e4 */"
    assert _e4_css(css).startswith(E4_CSS_START)
    assert [s for s, _b in _e4_rules(_e4_css(css), "data-narrow")] == [".b[data-narrow] .c"]
    js = "/* ===== part e4 js: drag a chat */\nfunction f() {\n}\n/* ===== end part e4 js */"
    assert _e4_js(js).startswith(E4_JS_START)
    for bad in (lambda: _e4_js("no block here"), lambda: _e4_css("/* ===== end part e4 */ /* ===== part e4: drag a chat */")):
        try:
            bad()
        except AssertionError:
            continue
        raise AssertionError("a checker passed a sample it should refuse")


# ---------------------------------------------------------------- part mk: build your AI from five layers (aimakeup b)
# Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md, "Part b, the design
# pass", and its Inputs table (the seven test_proto_mk_* rows). One component, two doors: the d3 picker's entry page
# (tabs Model and Who it is, under the scope bar) and the Settings sheet #sv-mk opened from Your models.

MK_JS_START = "/* ===== part mk js:"
MK_JS_END = "/* ===== end part mk js */"
MK_CSS_START = "/* ===== part mk:"
MK_CSS_END = "/* ===== end part mk */"
MK_ALONE_WORDS = ("Your prompt replaces HyperRelay's. The AI loses our instructions on how to use its tools and "
                  "work safely; the safety checks on what it may do stay on.")
MK_LIB_WORDS = "The personality library could not be read just now. Nothing was changed; try again."
MK_STATES = ("ignores", "soul-empty", "soul-full", "lib-bad", "imp-pdf", "imp-2mb", "imp-long", "alone-empty",
             "unsaved-scope", "unsaved-close", "ai-edit", "kb")


def _mk_block(text, start, end):
    i = text.find(start)
    assert i >= 0, "the part mk block is missing: %s" % start
    j = text.find(end, i)
    assert j > i, "the part mk block has no end: %s" % end
    return text[i:j]


def _mk_js(js=None):
    return _mk_block(_script() if js is None else js, MK_JS_START, MK_JS_END)


def _mk_css(css=None):
    return _mk_block(_style() if css is None else css, MK_CSS_START, MK_CSS_END)


def _js_str(src, name):
    """The value of a one-line string constant: const NAME = '...';"""
    m = re.search(r"const %s = '((?:[^'\\]|\\.)*)';" % name, src)
    assert m, "const %s is missing" % name
    return m.group(1).replace("\\'", "'")


def test_proto_mk_default_reading():
    """An entry with no make-up reads as Classic, every layer off but the role; a name outside the five is no pick."""
    js = _mk_js()
    presets = re.findall(r"\['(\w+)', '([^']+)', '", _const(js, "MK_PRESETS"))
    assert presets == [("off", "Off"), ("classic", "Classic"), ("default", "Default"),
                       ("safe", "Default safe mode"), ("pro", "Pro"), ("minimum", "Minimum")], presets
    read = _fn(js, "mkRead")
    assert "MK_PRESET_IDS.includes(p.preset) ? p.preset : ''" in read, "compared exactly; anything else is no pick"
    for d in ("on(r.soul, false)", "on(r.dreams, false)", "on(r.personality, false)", "on(r.role, true)"):
        assert d in read, d
    assert "mkRead(MK_SEED[eid])" in _fn(js, "mkProfOf"), "an entry with no seed reads through the same reader"
    seed = _const(js, "MK_SEED")
    assert "grok:" not in seed and "local:" not in seed, "an entry with no make-up is in the sample"
    assert re.search(r"preset: '(?!(?:off|classic|default|safe|pro|minimum)')[^']+'", seed), \
        "a preset name outside the five is in the sample"
    assert "|| 'classic'" in _fn(js, "mkOursEff"), "no pick shows Classic, today's prompt"
    assert "not picked yet" in _fn(js, "mkPromptHtml")


def test_proto_mk_soul_limits():
    """An empty soul says it adds nothing; a soul at 20,000 shows the count at the limit."""
    js = _mk_js()
    assert re.search(r"const MK_DOC_MAX = 20000;", js)
    row = _fn(js, "mkDocRowHtml")
    assert "adds nothing" in row, "an empty document says it adds nothing, even switched on"
    assert "its own words" in row, "the AI's own documents say so"
    count = _fn(js, "mkCountWords")
    assert "of ${mkNum(max)}" in count and "at the limit" in count
    ed = _fn(js, "mkEditorHtml")
    assert 'maxlength="${max}"' in ed and "mkCountWords(" in ed
    demo = _fn(js, "mkDemo")
    assert "mkFill(MK_DOC_MAX)" in demo and "soul = ''" in demo
    assert re.search(r"addEventListener\('input'.*?mkCountWords\(", js, re.S), "the count follows the typing"


def test_proto_mk_ai_edit_meanwhile():
    """The AI's own soul edit arriving during the person's edit offers both and never overwrites."""
    js = _mk_js()
    ai = _fn(js, "mkAiEdit")
    clash = [ln for ln in ai.splitlines() if "S.mkClash[key] = true" in ln]
    assert clash and "d.text !== d.base" in clash[0], "an edit in progress is marked, never overwritten"
    assert "d.text = text" not in clash[0]
    ed = _fn(js, "mkEditorHtml")
    assert "while you were editing" in ed
    assert 'data-act="mk-clash-mine"' in ed and 'data-act="mk-clash-theirs"' in ed
    theirs = _fn(js, "mkClashTheirs")
    assert "toast(" in theirs and "() =>" in theirs, "taking the AI's version can be undone"
    save = _fn(js, "mkSaveDraft")
    assert "S.mkClash[key]" in save and "d.base !== " in save, "a save over a document changed meanwhile asks first"
    assert "Undo its change" in _fn(js, "mkDocRowHtml") and "'mk-ai-undo'" in js


def test_proto_mk_alone_warning():
    """Alone shows the plan's replace warning word for word; Alone with an empty prompt is refused."""
    js = _mk_js()
    assert _js_str(js, "MK_ALONE_WARN") == MK_ALONE_WORDS
    ph = _fn(js, "mkPromptHtml")
    warn = [ln for ln in ph.splitlines() if "MK_ALONE_WARN" in ln]
    assert warn and "alone" in warn[0], "the warning shows whenever the person's prompt runs alone"
    how = _fn(js, "mkSetHow")
    assert ".text.trim()" in how and "cannot run alone" in how, "never an empty prompt by accident"
    assert ".text.trim()" in _fn(js, "mkRead"), "a stored alone with an empty prompt reads as under ours"
    bare = _js_str(js, "MK_OFF_BARE")
    for w in ("project rules", "memory", "safety checks"):
        assert w in bare, w
    assert "MK_OFF_BARE" in ph, "Off with nothing of theirs says what the AI then gets"


def test_proto_mk_import_states():
    """A .md import: Cancel, not text, 2 MB, over 50,000 (refused naming the limit, nothing stored), Re-import."""
    js = _mk_js()
    files = _const(js, "MK_FILES")
    assert ".pdf'" in files and "2 * 1024 * 1024" in files and "chars: " in files
    imp = _fn(js, "mkImport")
    for words in ("is not a text file", "nothing was saved", "Nothing was added", "mkNum(MK_PROMPT_MAX)"):
        assert words in imp, words
    push = imp.find("S.mkMine.push(")
    assert push > 0
    for guard in ("mkIsText(", "MK_PROMPT_MAX * 4", "> MK_PROMPT_MAX"):
        at = imp.find(guard)
        assert 0 <= at < push, "every refusal returns before anything is stored: %s" % guard
    assert "Re-imported" in imp and "replaced" in imp and "() =>" in imp
    row = _fn(js, "mkMineRowHtml")
    assert "Saved in HyperRelay" in row and 'data-act="mk-reimport"' in row and 'data-act="mk-mine-remove"' in row


def test_proto_mk_scope_marked():
    """Which scope is being edited is named at the top; a chat that differs from its profile shows it on the chip."""
    js, full = _mk_js(), _script()
    sc = _fn(js, "mkScopeHtml")
    for w in ("For this chat", "Save to this profile", "Override for this seat", "Editing this", "profile.</b>"):
        assert w in sc, w
    assert "mkScopeHtml(" in _fn(js, "mkTopHtml") and "mkTopHtml(" in _fn(full, "entryPageHtml")
    assert "mkScopeHtml(" in _fn(js, "mkSheetHtml")
    assert "mkSync();" in _fn(full, "render")
    assert "mkSyncChips(" in _fn(js, "mkSync")
    chips = _fn(js, "mkSyncChips")
    assert "mkDiffers(" in chips and "its own make-up" in chips
    back = _fn(js, "mkBackToProfile")
    assert "toast(" in back and "() =>" in back, "a chat's own changes are undone with one button, and that undoes"
    assert 'data-act="mk-back"' in sc


def test_proto_mk_unsaved_kept():
    """Switching scope or closing with unsaved words asks first and keeps the words."""
    js, full = _mk_js(), _script()
    sw = _fn(js, "mkScopeSet")
    assert "mkDirtyKeys()" in sw and "S.mkAsk = " in sw
    assert "S.mkDrafts" not in sw, "a scope switch never touches the words"
    guard = _fn(js, "mkGuard")
    assert "return false" in guard and "S.mkAsk = " in guard
    assert "mkGuard('close')" in _fn(full, "closeSheet")
    assert full.count("if (mkGuard('close')) closePop(true)") >= 2, "Escape and the chip again ask first"
    ask = _fn(js, "mkAskHtml")
    for w in ('id="mk-ask-save"', 'id="mk-ask-keep"', 'id="mk-ask-stay"', "keep them as a draft"):
        assert w in ask, w
    closed = _fn(js, "mkClosed")
    assert "kept as a draft" in closed and "S.mkDrafts" not in closed
    assert "Draft, not saved" in _fn(js, "mkDraftTag")


def test_proto_mk_states_reachable():
    """Every state the plan section lists opens from the Demo bar's Make-up list."""
    js = _mk_js()
    ids = re.findall(r"\{ id: '([\w-]+)', label: '", _const(js, "MK_DEMOS"))
    for s in MK_STATES:
        assert s in ids, s
    demo = _fn(js, "mkDemo")
    for s in MK_STATES:
        assert "'%s'" % s in demo, "mkDemo does nothing for %s" % s
    sel = [e for e in _doc() if e["attrs"].get("id") == "mk-demo"]
    assert sel and sel[0]["tag"] == "select" and sel[0]["attrs"].get("title")
    labels = [e for e in _doc() if e["tag"] == "label" and e["attrs"].get("for") == "mk-demo"]
    assert labels, "the Demo list is labelled"
    assert "t.id === 'mk-demo'" in js and "mkDemo(t.value)" in js


def test_proto_mk_two_doors():
    """The same component opens from the chat chip and from Settings > Your models; the old editors point to it."""
    full = _script()
    js = _mk_js(full)
    assert "mkWhoHtml(" in _fn(full, "entryPageHtml") and "mkWhoHtml(" in _fn(js, "mkSheetHtml")
    assert 'data-act="mk-open-entry"' in _fn(full, "entriesRosterHtml")
    assert "'mk'" in _const(full, "SHEET_VIEWS") and "mkSheetHtml()" in _fn(full, "renderSheet")
    assert _ids(_doc()).count("sv-mk") == 1 and _ids(_doc()).count("mk-kb") == 1
    head = _page()[:6000]
    assert "Part mk" in head and "#sv-mk" in head and "#mk-demo" in head
    assert "Legacy SOUL file" not in full and "identity.makeup" in full, "the old soul and dreams rows point here"
    form = _fn(full, "entryFormHtml")
    assert "Who it is" in form and 'data-ef="role"' not in form, "the parked instructions box points to Who it is"
    who = _fn(js, "mkWhoHtml")
    for part in ("mkPromptHtml(", "mkDocRowHtml(ctx, m, 'soul')", "mkDocRowHtml(ctx, m, 'dreams')",
                 "mkPersHtml(", "mkRoleHtml(", "mkDiaryHtml("):
        assert part in who, part


def test_proto_mk_library_and_model_rows():
    """The library-unreadable line word for word with nothing in its place; ignored settings shown, not hidden."""
    js = _mk_js()
    assert _js_str(js, "MK_LIB_BAD") == MK_LIB_WORDS
    pers = _fn(js, "mkPersHtml")
    bad = pers.find("MK_LIB_BAD")
    assert 0 <= bad < pers.find("S.mkLib.map("), "never the seeds in place of the person's library"
    assert 'data-act="mk-lib-retry"' in pers
    prof = _fn(js, "mkProfModelHtml")
    assert "pickerSettingsHtml(" in prof and "entryModelsHtml(" in prof, "the d3 rows, not a second picker"
    demo = _fn(js, "mkDemo")
    assert "temp: 0.7" in demo and "topP: 0.9" in demo, "a model that ignores both, from an entry that carries both"


def test_proto_mk_phone():
    """The phone: 44 px targets on every new control, the sheet above the keyboard, the actions in reach."""
    css, js = _mk_css(), _mk_js()
    phone = [sel for sel, _b in re.findall(r"([^{}]+)\{([^{}]*min-height:\s*var\(--tap\)[^{}]*)\}", css)]
    joined = " ".join(phone)
    for cls in (".mk-sw", ".mk-opt", ".mk-tabs button", ".mk-seg button", ".mk-l .sbtn"):
        assert cls in joined, cls
    assert re.search(r'\.frame\[data-kb="on"\] \.sheet\s*\{[^}]*bottom:', css)
    assert re.search(r'\.frame\[data-kb="on"\] \.mk-acts\s*\{[^}]*position:\s*sticky', css)
    sync = _fn(js, "mkSync")
    assert "S.form === 'phone'" in sync and "dataset.kb" in sync


def test_proto_mk_hunted_cases():
    """Cases found while drawing mk, beyond the Inputs rows."""
    js = _mk_js()
    # Claude Code runs its own prompt: the layers do not apply there, and the panel says so
    assert "Claude Code" in _fn(js, "mkWhoHtml")
    # removing the prompt in use falls back to ours, never to nothing, and says what the AI now gets
    rem = _fn(js, "mkMineRemove")
    assert "now gets" in rem and "() =>" in rem
    # a personality deleted while a profile uses it: the row says so instead of showing nothing
    assert "was deleted" in _fn(js, "mkPersHtml")
    # a locked personality cannot be edited or deleted, and says why
    assert "Locked" in _fn(js, "mkPersRowHtml") and "aria-disabled" in _fn(js, "mkPersRowHtml")
    # the diary asks for a folder before it switches on
    assert "folder first" in _fn(js, "mkDiaryToggle")
    # an entry removed while its Settings sheet is open
    assert "removed" in _fn(js, "mkSheetHtml")
    # a seat that turns its override off keeps its own picks for later
    assert "kept" in _fn(js, "mkScopeSet")


# ---------------------------------------------------------------- part ps: Persona (persona a, the design pass)
# Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md, Design points 1-7 and the
# Inputs table (the test_proto_ps_* rows). One panel, three doors: the chips by the chat box (docked beside the chat),
# the phone (a full-screen sheet) and Settings > Your models (a seat's defaults and its setup items).

PS_JS_START = "/* ===== part ps js:"
PS_JS_END = "/* ===== end part ps js */"
PS_CSS_START = "/* ===== part ps:"
PS_CSS_END = "/* ===== end part ps */"
PS_FIRST_WORDS = ("A persona gives your AI a name, a character and its own notes. It is a folder of text files you "
                  "own.")
PS_TIP_WORDS = ("A seat is a model with its own settings and key. Use it in chats and in your loops. You can switch "
                "its model inside any chat.")
PS_HINT_WORDS = "Name it after the account it bills to, like Work, Personal or the email you signed up with."
PS_STATES = ("first", "unreadable", "empty-file", "full-file", "folder-gone", "outside", "shared", "no-role",
             "role-gone", "ai-add", "ai-edit", "ai-delete", "ai-undo-conflict", "ai-while-editing", "ignored",
             "differs", "new-chat", "ai-setting", "picker", "save-fails", "kb", "set-first-run", "set-key-failed",
             "set-no-key", "set-twelve", "set-add", "set-add-abandon", "set-seat", "set-unnamed-key")
PS_OLD_WORDS = re.compile(r"who it is|layer|scope|make-?up", re.I)


def _ps_js(js=None):
    return _mk_block(_script() if js is None else js, PS_JS_START, PS_JS_END)


def _ps_css(css=None):
    return _mk_block(_style() if css is None else css, PS_CSS_START, PS_CSS_END)


def _ps_reach(js, name, seen=None):
    """The text of a function and of every ps...Html function it draws with, however deep."""
    seen = {} if seen is None else seen
    if name in seen:
        return seen
    seen[name] = _fn(js, name)
    for callee in set(re.findall(r"\b(ps\w+Html)\(", seen[name])):
        _ps_reach(js, callee, seen)
    return seen


def _ps_before(body, first, second, why):
    a, b = body.find(first), body.find(second)
    assert 0 <= a < b, "%s: %s must come before %s" % (why, first, second)


def test_proto_ps_first_visit():
    """No persona yet: the plan's one sentence and its two buttons; every row says what it does in one line."""
    js = _ps_js()
    assert _js_str(js, "PS_FIRST") == PS_FIRST_WORDS
    first = _fn(js, "psFirstHtml")
    assert "PS_FIRST" in first
    for act, words in (("ps-new", "Start from a template"), ("ps-use-folder", "Use an existing folder")):
        assert 'data-act="%s"' % act in first and words in first, words
    sec = _fn(js, "psPersonaSecHtml")
    _ps_before(sec, "psFirstHtml(", "psFilesHtml(", "no persona shows the first visit, not empty file rows")
    files = _const(js, "PS_FILES")
    # a2, 00:34: the personality moved to the shared library, so a persona keeps two files of its own
    assert files.count("what: '") == 2, "each of the two files says what it is for"
    for fn in ("psRoleRowHtml", "psBaseRowHtml", "psDiaryRowHtml"):
        assert "ps-what" in _fn(js, fn), "%s has no what-this-does line" % fn
    assert "The job it does" in _fn(js, "psRoleRowHtml")
    assert "'Persona'" in _fn(js, "psChipText"), "the chip reads Persona while none is set"
    # the first persona made in a chat becomes the seat's too, so the next new chat is not back at the first visit
    made = _fn(js, "psPersonaCreate")
    assert "!psSeatOf(" in made and "in this chat and new ones" in made


def test_proto_ps_unreadable_file():
    """A SOUL.md that cannot be read says so, offers Open and Change, and is never shown or saved as empty."""
    js = _ps_js()
    row = _fn(js, "psFileRowHtml")
    # a4 (19:04): Open comes from the shared three-control helper (was the row's own ps-file-open button)
    assert "cannot be read" in row and "psPathActsHtml(" in row and 'data-act="ps-folder-change"' in row
    _ps_before(row, "cannot be read", "adds nothing", "an unreadable file is never called empty")
    write = _fn(js, "psFileWrite")
    _ps_before(write, "cannot be read", "p.files[fid] = ", "nothing is written over a file that cannot be read")
    assert "return '" in write.split("p.files[fid] = ")[0] or "return `" in write.split("p.files[fid] = ")[0]


def test_proto_ps_file_limits():
    """An empty DREAMS.md says it adds nothing; a file at 20,000 characters shows the limit; past it says what is read."""
    js = _ps_js()
    assert re.search(r"const PS_FILE_MAX = 20000;", js)
    row = _fn(js, "psFileRowHtml")
    assert "adds nothing" in row and "psCountWords(" in row
    count = _fn(js, "psCountWords")
    assert "of ${psNum(PS_FILE_MAX)}" in count and "at the limit" in count and "only the first" in count
    demo = _fn(js, "psDemo")
    assert "psFill(PS_FILE_MAX)" in demo and "files.dreams = ''" in demo
    # the AI's own add is refused at the limit, and says so, before anything is written
    ai = _fn(js, "psAiChange")
    _ps_before(ai, "> PS_FILE_MAX", "psFileWrite(", "an add past the limit is refused before the write")


def test_proto_ps_folder_missing():
    """A persona folder that was moved or deleted: says so, offers Find it and Pick another, and loses nothing."""
    js = _ps_js()
    gone = _fn(js, "psFolderGoneHtml")
    for w in ("cannot find", 'data-act="ps-folder-find"', "Find it", 'data-act="ps-persona-other"', "Pick another",
              "Nothing was deleted", "still answers"):
        assert w in gone, w
    sec = _fn(js, "psPersonaSecHtml")
    _ps_before(sec, "psFolderGoneHtml(", "psFilesHtml(", "a missing folder shows no file rows as if they were empty")
    assert "p.gone" in _fn(js, "psFileWrite"), "nothing is written into a folder that is not there"


def test_proto_ps_changed_outside():
    """A file changed outside the IDE: the row says so in the plan's words; unsaved words in the editor are kept."""
    js = _ps_js()
    assert _js_str(js, "PS_OUTSIDE") == "changed outside, read on the next reply"
    assert "PS_OUTSIDE" in _fn(js, "psFileRowHtml")
    assert "outside.soul = true" in _fn(js, "psDemo")
    # a4 (19:00): the file is open in the IDE's editor, whose own outside-change bar offers both (was psEditorHtml)
    sync = _fn(js, "psFilesSync")
    assert "S.fConflict[" in sync and "'another app'" in sync and "S.fDirty[" in sync
    assert "delete p.outside[fid]" in _fn(js, "psFileWrite"), "a save from here is the newest version again"


def test_proto_ps_shared_persona():
    """Two seats sharing one persona: both are named on the persona row, and a file change says where it applies."""
    js = _ps_js()
    used = _fn(js, "psUsedBy")
    assert "persona === pid" in used
    row = _fn(js, "psPersonaRowHtml")
    # a2, 00:38: the row says "Used by: <seats>, <n> chats" through psUsedWords
    assert "psUsedWords(" in row and "psUsedBy(" in _fn(js, "psUsedWords") and "Used by: " in _fn(js, "psUsedWords")
    seats = _const(js, "PS_SEATS")
    assert len(re.findall(r"persona: 'banyan'", seats)) == 2, "the sample shares Banyan between two seats"
    assert _js_str(js, "PS_SHARED_LINE") == "Changes here apply everywhere this persona is used"
    assert "PS_SHARED_LINE" in _fn(js, "psFilesHtml")


def test_proto_ps_files_named():
    """The persona row names its folder and its two files; Open, Show in folder, Change; a real folder picker."""
    js = _ps_js()
    files = _const(js, "PS_FILES")
    for f in ("SOUL.md", "DREAMS.md"):
        assert "file: '%s'" % f in files, f
    assert _js_str(js, "PS_LIB_HOME") == "~/HyperRelay/personalities", "a2: personalities live in one library"
    assert _js_str(js, "PS_HOME") == "~/HyperRelay/personas"
    row = _fn(js, "psPersonaRowHtml")
    assert "p.folder" in row and "persona.json" in row
    # a4 (19:04): the folder's Open, Show in folder and Copy path come from one helper (was ps-folder-show)
    assert 'data-act="ps-folder-change"' in row and "psPathActsHtml(" in row
    frow = _fn(js, "psFileRowHtml")
    assert "f.file" in frow and "psPathActsHtml(" in frow and "psSwHtml(" in frow
    assert 'data-act="ps-file-open"' in _fn(js, "psPathActsHtml")
    assert 'role="switch"' in _fn(js, "psSwHtml") and "aria-checked" in _fn(js, "psSwHtml"), "one switch, drawn once"
    pick = _fn(js, "psFolderPickerHtml")
    for w in ('data-act="ps-fp-go"', "Recent folders", 'id="ps-path"', "Use this folder", 'data-act="ps-fp-up"',
              "New folder"):
        assert w in pick, "the folder picker lacks %s" % w
    check = _fn(js, "psPathCheck")
    for w in ("does not exist", "is a file, not a folder", "HyperRelay's own"):
        assert w in check, w
    use = _fn(js, "psFolderUse")
    _ps_before(use, "psPathCheck(", "p.folder = ", "a refused path changes nothing")
    # Open is the editor on the .md file, never a text box in the panel
    assert "<textarea" not in "".join(_ps_reach(js, "psPanelHtml").values())
    # a4 (19:02): no in-panel text editors remain; Open is the IDE's own editor tab (was a textarea in psEditorHtml)
    assert "<textarea" not in js and "openFile(" in _fn(js, "psOpenRef")
    # the diary's folder goes through the same picker, and defaults to the persona's own diary folder
    diary = _fn(js, "psDiaryRowHtml")
    assert "psSwHtml(" in diary and "/diary" in diary and 'data-act="ps-diary-folder"' in diary


def test_proto_ps_role_one_home():
    """The Model part has no role row on any door; the Role row holds the pick and the switch; no role; a gone role."""
    js = _ps_js()
    model_part = _ps_reach(js, "psModelSecHtml")
    for name, body in model_part.items():
        assert not re.search(r"\bRole\b|psRole|ps-role|roleOn|\.role\b", body), \
            "a role row is in the Model part: %s" % name
    assert len(re.findall(r"psRoleRowHtml\(", js)) == 2, "the Role row is drawn in one place"
    assert "psRoleRowHtml(" in _fn(js, "psPersonaSecHtml")
    row = _fn(js, "psRoleRowHtml")
    assert "<select" in row and "psSwHtml(" in row, "the pick and its switch share the row"
    assert "No role" in row and "the AI has no set job" in row
    assert "no longer exists" in row and "Pick another" in row
    assert 'data-act="ps-roles"' in row and "Manage roles" in row
    # one component on every door: the Settings sheet draws the same two parts
    sheet = _fn(js, "psSeatSheetHtml")
    assert "psModelSecHtml(" in sheet and "psPersonaSecHtml(" in sheet
    panel = _fn(js, "psPanelHtml")
    assert "psModelSecHtml(" in panel and "psPersonaSecHtml(" in panel
    order = _fn(js, "psPersonaSecHtml")
    _ps_before(order, "psPersonaRowHtml(", "psRoleRowHtml(", "Persona, then Role")
    _ps_before(order, "psRoleRowHtml(", "psBaseRowHtml(", "Role, then Base instructions")
    _ps_before(order, "psBaseRowHtml(", "psDiaryRowHtml(", "Base instructions, then Diary")


def test_proto_ps_ai_delete_asks():
    """The AI's delete of one dream asks first, in plain words, showing that section only; No writes nothing."""
    js = _ps_js()
    ai = _fn(js, "psAiChange")
    guard = [ln for ln in ai.splitlines() if "ch.verb === 'delete'" in ln and "psAiAsk(" in ln]
    assert guard and "!ch.agreed" in guard[0] and "return" in guard[0], "a delete not yet agreed to asks and stops"
    _ps_before(ai, "psAiAsk(", "psFileWrite(", "the question comes before any write")
    assert "psFileWrite(" not in _fn(js, "psAiAsk"), "asking writes nothing"
    card = _fn(js, "psCardHtml")
    for w in ("wants to delete", "Delete it", "Keep it", 'data-act="ps-ai-yes"', 'data-act="ps-ai-no"', "c.before"):
        assert w in card, w
    assert "psFileWrite(" not in _fn(js, "psAiDeleteNo")
    yes = _fn(js, "psAiDeleteYes")
    assert "agreed = true" in yes and "psAiChange(" in yes
    # words that came from a web page or a file ask first too (the untrusted-input rule)
    src = [ln for ln in ai.splitlines() if "ch.src" in ln and "psAiAsk(" in ln]
    assert src and "return" in src[0]
    assert 'data-act="ps-ai-undo"' in card, "an applied change carries Undo"


def test_proto_ps_ai_undo_conflict():
    """Undo after the person edited the same section keeps both and says so; an AI edit during theirs offers both."""
    js = _ps_js()
    undo = _fn(js, "psAiUndo")
    assert "!== c.left" in undo, "the section is compared with what the AI left"
    clash = undo.split("!== c.left")[1]
    assert "before the AI" in clash and "'both'" in clash
    card = _fn(js, "psCardHtml")
    assert "none of your words were replaced" in card
    # a4 (19:00): the AI writes the file; open with unsaved words, the IDE editor's own bar (Reload / Keep mine /
    # Compare, Reload with Undo) offers both, and never writes over them (was psEditorHtml's clash)
    ai = _fn(js, "psAiChange")
    assert "S.ps.ed" not in ai and "psFileWrite(" in ai
    sync = _fn(js, "psFilesSync")
    _ps_before(sync, "if (S.fDirty[p])", "dropBuffer(p)", "unsaved words in the editor are never overwritten")
    assert "'the AI'" in sync
    full = _script()
    assert "Keep mine" in _fn(full, "conflictHtml") and "toast(" in _fn(full, "conflictDo")


def test_proto_ps_chat_ignored_setting():
    """A setting the seat carries that this model does not take is shown greyed with its reason, never hidden."""
    js = _ps_js()
    ign = _fn(js, "psIgnoredHtml")
    assert "ignoredRow(" in ign and "does not take it" in ign
    assert "psIgnoredHtml(" in _fn(js, "psModelSecHtml") and "psIgnoredHtml(" in _fn(js, "psAnswerSecHtml")
    ans = _fn(js, "psAnswerSecHtml")
    assert "not used by" in ans, "a folded Answer style still says a setting is not used"
    demo = _fn(js, "psDemo")
    assert "temp: 0.7" in demo and "topP: 0.9" in demo


def test_proto_ps_chat_sections():
    """Model, Persona, Answer style, in that order; Answer style folded closed; no Advanced while nothing works."""
    js = _ps_js()
    panel = _fn(js, "psPanelHtml")
    _ps_before(panel, "psModelSecHtml(", "psPersonaSecHtml(", "Model first")
    _ps_before(panel, "psPersonaSecHtml(", "psAnswerSecHtml(", "Answer style last")
    assert "answer: false" in _fn(js, "psFresh"), "Answer style starts folded"
    ans = _fn(js, "psAnswerSecHtml")
    assert "S.ps.open.answer" in ans and "psFoldHtml(" in ans
    assert 'aria-expanded="${open}"' in _fn(js, "psFoldHtml")
    for w in ("Temperature", "Top-p", "Longest reply"):
        assert w in ans, w
    chat_part = "".join(_ps_reach(js, "psPanelHtml").values())
    assert "Advanced" not in chat_part and "psSoonHtml(" not in chat_part
    soon = _fn(js, "psSoonHtml")
    for w in ("Coming soon", "PS_SOON", "disabled"):
        assert w in soon, w
    for w in ("Stop sequences", "Seed", "Request timeout"):
        assert w in _const(js, "PS_SOON"), w
    assert "psSoonHtml(" in _fn(js, "psSeatSheetHtml")
    assert "soon: false" in _fn(js, "psFresh"), "the Coming soon rows start folded in Settings"


def test_proto_ps_chat_no_setup_items():
    """Display name, provider, API key, endpoint, cloud project and context window never show in the chat panel."""
    js = _ps_js()
    setup = re.findall(r"\{ id: '(\w+)', label: '([^']+)'", _const(js, "PS_SETUP"))
    assert [s[0] for s in setup] == ["name", "provider", "key", "endpoint", "project", "context"], setup
    chat_part = _ps_reach(js, "psPanelHtml")
    assert "psSetupHtml" not in chat_part
    for name, body in chat_part.items():
        for _id, label in setup:
            assert label not in body, "%s shows the setup item %s" % (name, label)
        assert "PS_SETUP" not in body, name
    sheet = _ps_reach(js, "psSeatSheetHtml")
    assert "psSetupHtml" in sheet and "PS_SETUP" in sheet["psSetupHtml"]
    # the chat's Key row shows only when the provider has more than one key, and shows names only
    key = _fn(js, "psKeyPickHtml")
    assert "length < 2" in key and "return ''" in key and "last4" not in key


def test_proto_ps_chat_new_starts_default():
    """A new chat starts from the seat's defaults, not from the last chat's own settings."""
    full = _script()
    js = _ps_js(full)
    assert "S.ps.chat[chatId] || {}" in _fn(js, "psChatOwn"), "a chat's own settings are kept under its own id"
    new = _fn(full, "newChat")
    assert "S.ps.chat" not in new and "S.chatModel" not in new, "a new chat copies nothing from another chat"
    demo = _fn(js, "psDemo")
    assert "newChat(" in demo and "starts from" in demo
    eff = _fn(js, "psEff")
    assert "psSeatOf(" in eff and "psChatOwn(" in eff


def test_proto_ps_chat_differs():
    """While a chat differs: the chip dot, the top line and its two buttons, a reset per row, an Undo per change."""
    js = _ps_js()
    assert _js_str(js, "PS_OWN_LINE") == "This chat has its own settings"
    top = _fn(js, "psTopHtml")
    _ps_before(top, "psDiffers(", "PS_OWN_LINE", "the line shows only while the chat differs")
    for act, words in (("ps-make-defaults", "Make these my defaults"), ("ps-reset-all", "Reset to defaults")):
        assert 'data-act="%s"' % act in top and words in top, words
    assert 'data-act="ps-row-reset"' in _fn(js, "psRowReset") and "psChangedKeys(" in _fn(js, "psRowReset")
    reach = _ps_reach(js, "psPanelHtml")
    for fn in ("psModelPickHtml", "psLevelHtml", "psKeyPickHtml", "psSliderHtml", "psAnswerSecHtml", "psPersonaRowHtml",
               "psRoleRowHtml", "psBaseRowHtml"):
        assert "psRowReset(" in reach[fn], "%s has no reset of its own" % fn
    for fn in ("psSet", "psModelSet", "psMakeDefaults", "psResetAll", "psRowResetDo", "psFileSwitch"):
        body = _fn(js, fn)
        assert "toast(" in body and "() =>" in body, "%s has no Undo" % fn
    chips = _fn(js, "psSyncChips")
    assert "psDiffers(" in chips and "ps-dot" in chips and "its own settings" in chips
    assert "psSyncChips(" in _fn(js, "psSync") and "psSync();" in _fn(_script(), "render")
    # a model change in a chat never changes the seat; one button keeps it
    chat_only = _fn(js, "psModelSet").split("/* this chat only */")
    assert len(chat_only) == 2 and "e.set" not in chat_only[1] and "S.chatModel[" in chat_only[1]
    keep = _fn(js, "psModelPickHtml")
    assert 'data-act="ps-seat-model"' in keep and "Make this the seat" in keep
    # Make these my defaults says what it reaches before a loop on the seat is surprised
    assert "loops" in _fn(js, "psMakeDefaults")


def test_proto_ps_settings_first_run():
    """No key at all: the keys group opens by itself and Add a model carries the key step in the same flow."""
    js = _ps_js()
    opened = _fn(js, "psKeysOpen")
    _ps_before(opened, "!psAnyKey()", "storeGet('pskeys')", "a first run opens the group whatever was remembered")
    assert "storeSet('pskeys'" in _fn(js, "psKeysToggle"), "open or closed is remembered"
    assert "['provider', 'key', 'model']" in _const(js, "PS_ADD_STEPS")
    flow = _fn(js, "psAddFlowHtml")
    assert 'id="ps-add-key"' in flow and "PS_KEY_HINT" in flow, "the key is added inside the flow"
    assert "openSettings(" not in flow and "data-go=" not in flow, "the flow never sends the person elsewhere"
    group = _fn(js, "psModelsGroupHtml")
    assert "No models yet" in group and 'data-act="ps-add-start"' in group
    assert "S.ps.keys = []" in _fn(js, "psDemoSettings")


def test_proto_ps_settings_key_warning():
    """A refused key: the folded line warns and names it, the card says last call failed; no key is fixed in place."""
    js = _ps_js()
    summ = _fn(js, "psKeysSummary")
    for w in ("all working", "was refused", "has no key"):
        assert w in summ, w
    status = _fn(js, "psSeatStatus")
    for w in ("Works", "No key", "Last call failed"):
        assert w in status, w
    card = _fn(js, "psSeatCardHtml")
    assert "psSeatStatus(" in card and "psStHtml(" in card
    assert 'class="word"' in _fn(js, "psStHtml"), "the dot's meaning is in words, not colour alone"
    assert 'data-act="ps-seat-edit"' in card and 'data-act="ps-seat-default"' in card
    keys = _fn(js, "psKeysGroupHtml")
    assert "psKeysSummary(" in keys and "ps-warn" in keys
    setup = _fn(js, "psSetupHtml")
    assert 'data-act="ps-key-add"' in setup and "psKeyFormHtml(" in setup, "Edit offers Add a key in place"
    form = _fn(js, "psKeyFormHtml")
    assert "PS_KEY_HINT" in form and 'type="password"' in form
    assert _js_str(js, "PS_KEY_HINT") == PS_HINT_WORDS


def test_proto_ps_settings_models_first():
    """Your models is the first group, Add a model above the cards; API keys and providers folded with its line."""
    full = _script()
    js = _ps_js(full)
    assert "psSettingsHtml(" in _fn(full, "settingsPaneHtml")
    page = _fn(js, "psSettingsHtml")
    _ps_before(page, "psModelsGroupHtml(", "psKeysGroupHtml(", "Your models comes first")
    _ps_before(page, "psKeysGroupHtml(", "'models.websearch'", "Web search follows")
    group = _fn(js, "psModelsGroupHtml")
    assert "Your models" in group
    _ps_before(group, 'data-act="ps-add-start"', "psSeatCardHtml(", "Add a model sits above the cards")
    keys = _fn(js, "psKeysGroupHtml")
    assert "API keys and providers" in keys and 'aria-expanded="${open}"' in keys
    for row in ("'models.pools'", "'models.guides'"):
        assert row in keys, "the folded group holds %s" % row
    assert "Use by default" in _fn(js, "psKeyRowHtml")
    assert _js_str(js, "PS_SEAT_TIP") == PS_TIP_WORDS and "PS_SEAT_TIP" in page
    assert "storeSet('pstip'" in js, "the tip is shown once"
    assert "for (let i = S.entries.length; i < 12" in _fn(js, "psDemoSettings"), "twelve models are in the Demo list"


def test_proto_ps_settings_add_flow():
    """Add a model abandoned at the key step lists nothing half-made; only the last step adds the key and the seat."""
    js = _ps_js()
    assert len(re.findall(r"S\.entries\.push\(", js)) == 1 and "S.entries.push(" in _fn(js, "psAddDone")
    assert len(re.findall(r"S\.ps\.keys\.push\(", js)) == 2
    assert "S.ps.keys.push(" in _fn(js, "psAddDone") and "S.ps.keys.push(" in _fn(js, "psKeySave")
    for fn in ("psAddCancel", "psAddNext", "psAddBack"):
        body = _fn(js, fn)
        assert ".push(" not in body, "%s adds something before the flow is done" % fn
    assert "Nothing was added" in _fn(js, "psAddCancel")
    nxt = _fn(js, "psAddNext")
    assert "psKeyRefusal(" in nxt, "the key is checked inside the flow"
    for w in ("Paste the key first", "did not accept"):
        assert w in _fn(js, "psKeyRefusal"), w
    done = _fn(js, "psAddDone")
    _ps_before(done, "already have a seat named", "S.entries.push(", "a taken name is refused before anything is added")
    assert "toast(" in done and "() =>" in done
    # a key added on its own offers a seat, pre-filled, through the same flow
    assert "Make a seat with it" in _fn(js, "psKeysGroupHtml") and "psAddStart(" in js
    # a key with no name gets the provider's name and a number, and its seat asks for a name
    assert "key ${" in _fn(js, "psKeyName")
    assert "Name this key" in _fn(js, "psSeatCardHtml")


def test_proto_ps_no_old_name():
    """The old name and the engine's words appear nowhere in the part."""
    js, css = _ps_js(), _ps_css()
    for where, text in (("script", js), ("styles", css)):
        hit = PS_OLD_WORDS.search(text)
        assert not hit, "the part's %s say %r" % (where, hit.group(0) if hit else "")
    head = _page()[:9000]
    i = head.find("Part ps")
    assert i > 0, "the header comment names part ps"
    para = head[i:head.find("-->", i)]
    assert not PS_OLD_WORDS.search(para), "the header's own paragraph uses the old words"
    assert "Chat settings" in _fn(js, "psHeadHtml") and "'Persona'" in _fn(js, "psPersonaSecHtml")
    assert "'Persona'" in _fn(js, "psChipText"), "the chip says Persona when none is set"


def test_proto_ps_seat_names_its_key():
    """A seat shows its key's name in the chat picker, on the seat card and in the loop builder; never the key."""
    full = _script()
    js = _ps_js(full)
    label = _fn(js, "psSeatLabel")
    assert "psKeyName(" in label and "last4" not in label
    for where, body in (("the chat picker", _fn(js, "psSeatPickHtml")), ("the seat card", _fn(js, "psSeatCardHtml")),
                        ("the loop builder", _fn(full, "seatEntryHtml"))):
        assert "psSeatLabel(" in body, where
        assert "last4" not in body, where
    pick = _fn(js, "psSeatPickHtml")
    assert "Other models" not in js, "the seat is the one thing picked"
    assert "entryList()" in pick
    assert "Use by default" in _fn(js, "psKeyRowHtml") and "psKeyDefault(" in js


def test_proto_ps_doors():
    """Three doors, one panel: docked beside the chat, a full-screen sheet on the phone, a seat's sheet in Settings."""
    full = _script()
    js, css = _ps_js(full), _ps_css()
    click = full[full.find("document.addEventListener('click'"):]
    _ps_before(click, "psDoor(t, d.chat)", "openPop(d.pop, t, d.chat)", "the chip opens the panel, not a popover")
    door = _fn(js, "psDoor")
    assert "S.form === 'phone'" in door and "openSheet('ps')" in door and "S.ps.dock = " in door
    assert "return 'ps'" in _fn(full, "rightView"), "one dock beside the chat, never two"
    assert "psPanelHtml(" in _fn(full, "renderRail") and "PS_W" in _fn(full, "rightW")
    assert "'ps'" in _const(full, "SHEET_VIEWS") and "psSheetHtml()" in _fn(full, "renderSheet")
    assert _ids(_doc()).count("sv-ps") == 1
    sheet = _fn(js, "psSheetHtml")
    assert "psSeatSheetHtml(" in sheet and "psPanelHtml(" in sheet
    assert re.search(r'\.frame\[data-form="phone"\] #sheet\[data-view="ps"\]\s*\{[^}]*top:\s*0', css), \
        "the phone's sheet is full-screen"
    head = _page()[:9000]
    assert "Part ps" in head and "#sv-ps" in head and "#ps-demo" in head
    assert "Part mk" in _page()[:6000], "the earlier part's header lines are still where its test reads them"
    assert "S.ps.dock = null" in _fn(full, "setPanel"), "opening another side panel folds this one away"
    assert "psDockClose()" in _fn(full, "closeRight")


def test_proto_ps_phone():
    """The phone: 44 px targets on every new control, the sheet above the keyboard, the actions in reach."""
    css, js = _ps_css(), _ps_js()
    phone = [sel for sel, _b in re.findall(r"([^{}]+)\{([^{}]*min-height:\s*var\(--tap\)[^{}]*)\}", css)]
    joined = " ".join(phone)
    for cls in (".ps-sw", ".ps-fold", ".ps-sel", ".ps-chip", ".ps-p .sbtn", ".ps-opt", ".ps-in"):
        assert cls in joined, cls
    assert re.search(r'\.frame\[data-kb="on"\] \.ps-acts\s*\{[^}]*position:\s*sticky', css)
    # a4 (19:00): the panel's own editor is gone (was .ps-ed above the keyboard); the phone edits in the Files editor
    kb = _fn(js, "psSyncKb")
    assert "S.form === 'phone'" in kb and "dataset.kb = 'on'" in kb
    assert "psSyncKb(" in _fn(js, "psSync")


def test_proto_ps_states_reachable():
    """Every state in the plan's Inputs table opens from the Demo bar's Persona list, through a person's doors."""
    js = _ps_js()
    ids = re.findall(r"\{ id: '([\w-]+)', label: '", _const(js, "PS_DEMOS"))
    for s in PS_STATES:
        assert s in ids, s
    assert "psDemoSettings(" in _fn(js, "psDemo")
    demo = _fn(js, "psDemo") + _fn(js, "psDemoSettings")
    for s in PS_STATES:
        assert "'%s'" % s in demo, "psDemo does nothing for %s" % s
    assert "psOpen(" in demo and "openSettings('models')" in demo and "psSeatEdit(" in demo, "all three doors"
    sel = [e for e in _doc() if e["attrs"].get("id") == "ps-demo"]
    assert sel and sel[0]["tag"] == "select" and sel[0]["attrs"].get("title")
    labels = [e for e in _doc() if e["tag"] == "label" and e["attrs"].get("for") == "ps-demo"]
    assert labels, "the Demo list is labelled"
    assert "t.id === 'ps-demo'" in js and "psDemo(t.value)" in js


def test_proto_ps_no_lost_words():
    """A save that fails keeps the words in the editor; closing with unsaved words asks first."""
    js = _ps_js()
    # a4 (19:00): the save is the IDE editor's own (was psEdSave / psEdClose): marked saved only after the persona's
    # write; a refusal says why, keeps the words, and offers Retry; closing a tab with unsaved words asks first
    full = _script()
    fin = _fn(full, "finishSave")
    _ps_before(fin, "psEditorWrite(", "delete S.fDirty[path]", "marked saved only after the write")
    fail = fin.split("const why = psEditorWrite(")[1].split("S.fDisk[path] = text")[0]
    assert "st: 'failed'" in fail and "Your words are still here" in fail and "return" in fail
    assert "fDirty" in _fn(full, "closeFileTab"), "unsaved words ask before the tab closes"
    assert "Not saved" in _fn(js, "psFileWrite") and "'save-fails'" in _fn(js, "psDemo")
    # the new-persona form keeps what was typed when it refuses
    make = _fn(js, "psPersonaCreate")
    _ps_before(make, "n.err = ", "S.ps.personas.push(", "a refused name adds nothing")
    assert "n.name = ''" not in make


def test_proto_ps_hunted_cases():
    """Cases found while drawing ps, beyond the Inputs rows."""
    full = _script()
    js = _ps_js(full)
    # Claude Code runs its own instructions: the Persona part says so instead of offering rows that do nothing
    assert "Claude Code" in _fn(js, "psPersonaSecHtml")
    # a new persona: an empty name and a name already taken are refused, and the folder it will live in is shown
    make = _fn(js, "psPersonaCreate")
    assert "Give it a name" in make and "psNameTaken(" in make
    assert "already have a persona named" in _fn(js, "psNameTaken")
    assert "PS_HOME" in _fn(js, "psNewHtml")
    # a persona removed while a seat or a chat still picks it: named, with Pick another, never a blank row
    assert "was removed" in _fn(js, "psPersonaSecHtml")
    # your own instructions with nothing in them cannot replace ours
    base = _fn(js, "psBaseSet")
    assert "is empty" in base and "PS_ALONE_WARN" in _fn(js, "psBaseRowHtml")
    # a seat removed while its Settings sheet is open
    assert "was removed" in _fn(js, "psSeatSheetHtml")
    # the AI's setting change is for this chat only: it never writes the seat's defaults
    ai = _fn(js, "psAiSetting")
    assert "S.chatModel[" in ai and ".set" not in ai and "S.ps.seat" not in ai
    assert "Your defaults are unchanged" in _fn(js, "psCardHtml")
    # the dock follows the chat on screen, and leaves with the chat screens
    assert "PS_DOCK_SCREENS.includes(S.screen)" in _fn(js, "psDockOn")
    assert "d.chat = " in _fn(js, "psSyncDock")
    # removing a key seats still use says which seats lose it, and can be undone
    rem = _fn(js, "psKeyRemove")
    assert "psSeatsOnKey(" in rem and "toast(" in rem and "() =>" in rem
    # a key name already used for that provider is refused before it is saved
    save = _fn(js, "psKeySave")
    _ps_before(save, "psKeyRefusal(", "S.ps.keys.push(", "a second key of the same name is refused")
    assert "already have a key named" in _fn(js, "psKeyRefusal")
    # a file missing from a folder that is there: offered to be made, never read as empty
    frow = _fn(js, "psFileRowHtml")
    # a4 (19:00): Open on a part with no file makes it empty and opens it (was a separate Make it button)
    assert "is not in the folder" in frow and "Open makes it" in frow
    # Escape closes the panel's own page (the folder picker, the editor) before anything behind it
    assert re.search(r"addEventListener\('keydown'.*?psEscape\(", js, re.S)
    # the sample resets with the rest: another sample or a Demo pick starts the part fresh
    assert "psReset()" in _fn(js, "psDemo") and "psReset();" in _fn(full, "setSample")
    # one sample shape still: the part reads the person's seats from the state
    assert len(re.findall(r"\bENTRIES\b", full)) == 2


def test_ps_checkers_catch_bad_samples():
    """Each ps checker refuses a sample that breaks its rule."""
    for bad in (lambda: _ps_js("no block here"), lambda: _ps_css("/* ===== end part ps */ /* ===== part ps: x */"),
                lambda: _ps_before("b then a", "a", "b", "order")):
        try:
            bad()
        except AssertionError:
            continue
        raise AssertionError("a checker passed a sample it should refuse")
    assert PS_OLD_WORDS.search("the Who it is tab") and PS_OLD_WORDS.search("a makeup layer")
    assert not PS_OLD_WORDS.search("Persona, Role, Base instructions, Diary")


# ---------------------------------------------------------------- part ps, a2: the 2026-12-03 rulings drawn
# Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md, "Inputs and their classes
# (part a2)" and the rulings of 00:29 (the usual setup), 00:34 (roles are jobs, personalities are a shared library,
# the move-them offer), 00:38 (New with Copy from, Duplicate, Used by) and 00:40 (each part Own / Shared / Copy).

PS_A2_STATES = ("usual-setup", "usual-none", "usual-role-gone", "roles", "lib", "lib-twelve", "move-offer",
                "move-done", "move-undone", "move-failed", "new-copy", "new-taken", "duplicate", "dup-shared",
                "used-by", "parts", "part-own", "part-source-gone", "two-writers", "copy-fails")


def _ps_a2_reach(js, ids):
    """Each a2 state is in the Demo list and psDemo (or psDemoSettings) does something for it."""
    listed = re.findall(r"\{ id: '([\w-]+)', label: '", _const(js, "PS_DEMOS"))
    demo = _fn(js, "psDemo") + _fn(js, "psDemoSettings")
    for s in ids:
        assert s in listed, "the Demo list lacks %s" % s
        assert "'%s'" % s in demo, "psDemo does nothing for %s" % s


def test_proto_ps_usual_setup():
    """Picking a persona brings its usual Personality, Role and Base instructions; model settings stay with the model."""
    js = _ps_js()
    keys = _const(js, "PS_USUAL_KEYS")
    assert re.findall(r"'(\w+)'", keys) == ["personality", "role", "base"], keys
    for model_key in ("model", "effort", "thinking", "temp", "reply", "key"):
        assert "'%s'" % model_key not in keys, "a model setting rides with the persona: %s" % model_key
    personas = _const(js, "PS_PERSONAS")
    assert "usual: { personality: 'warm-dry', role: 'Supervisor', base: 'default' }" in personas
    # picking fills the usual rows, and only the ones the persona has; a role that is gone is not filled in
    pick = _fn(js, "psPersonaPick")
    assert "PS_USUAL_KEYS" in pick and "p.usual" in pick and "psSet(" in pick
    assert "psUsualPatch(p)" in pick, "picking applies the usual rows, not only names them"
    assert "usual setup" in pick, "the toast says the usual setup came along"
    fill = _fn(js, "psUsualPatch")
    assert "psRoles()" in fill and "roleOn" in fill, "a usual role is filled only while it exists, switched on"
    # the persona row says so, offers Save as <name>'s usual setup, and names a usual role that no longer exists
    row = "".join(_ps_reach(js, "psPersonaRowHtml").values())
    assert "brings its usual setup" in row and "Picking ${esc(p.name)}" in row
    assert 'data-act="ps-usual-save"' in row and "'s usual setup" in row
    usual = _fn(js, "psUsualHtml")
    assert "no longer exists" in usual and "Pick another" in usual and 'data-act="ps-role-pick"' in usual
    # no usual setup yet: the rows stay as the chat has them and saving one is offered
    assert "has no usual setup yet" in usual
    # a row changed for this chat says so, on the row itself
    mark = _fn(js, "psUsualMark")
    assert "changed for this chat" in mark.lower() and "psChatOwn(" in mark, "only a change this chat made says so"
    for fn in ("psRoleRowHtml", "psBaseRowHtml", "psPersonalityRowHtml"):
        assert "psUsualMark(" in _fn(js, fn), "%s has no changed-for-this-chat mark" % fn
    save = _fn(js, "psUsualSave")
    assert "p.usual = " in save and "toast(" in save and "() =>" in save, "saving the usual setup can be undone"
    _ps_a2_reach(js, ("usual-setup", "usual-none", "usual-role-gone"))


def test_proto_ps_roles_are_jobs():
    """Supervisor, Worker, Helper and Reviewer are built in; the person's own are listed under them; the row's help."""
    full = _script()
    js = _ps_js(full)
    built = re.findall(r"\['(\w[\w ]*)', '", _const(js, "PS_ROLES_BUILT"))
    assert built == ["Supervisor", "Worker", "Helper", "Reviewer"], built
    roles = _fn(js, "psRoles")
    _ps_before(roles, "PS_ROLES_BUILT", "S.ps.roles", "the built-in jobs come first, the person's own under them")
    row = _fn(js, "psRoleRowHtml")
    _ps_before(row, 'label="Built in"', 'label="Your own roles"', "Built in, then the person's own")
    assert "The job it does in a chat or a loop" in row
    # the person's own job is in the sample, beside the four
    assert "'Tester'" in _const(js, "PS_ROLES_OWN")
    # Settings shows the same list: the roles row reads it from the part, never a second copy
    assert "psRolesItems()" in _fn(full, "wideHtml")
    items = _fn(js, "psRolesItems")
    assert "psRoles()" in items and "Built in" in items
    # roles that read like personalities point at the move offer from the Role row
    assert "psMoveCandidates()" in row and "openSettings" not in row
    _ps_a2_reach(js, ("roles",))


def test_proto_ps_personality_library():
    """Personalities are one shared library in Settings: a card each with Used by, New, Edit and Delete; it filters."""
    full = _script()
    js, css = _ps_js(full), _ps_css()
    assert _js_str(js, "PS_LIB_HOME") == "~/HyperRelay/personalities"
    assert "PERSONALITY.md" not in _const(js, "PS_FILES"), "a persona folder keeps only its own soul and dreams"
    # its own place: Settings > Agent identity, beside Personas
    pane = _fn(full, "settingsPaneHtml")
    assert "sec.id === 'identity'" in pane and "psIdentityHtml()" in pane
    ident = _fn(js, "psIdentityHtml")
    _ps_before(ident, "psPersonasGroupHtml(", "psLibGroupHtml(", "Personas, then Personalities beside them")
    card = _fn(js, "psLibCardHtml")
    assert "Used by: " in card and "psLibUsedBy(" in card
    # a4 (19:02): the card's Edit became Open (the file in the IDE's editor), Show in folder and Copy path
    assert 'data-act="ps-lib-del"' in card and "psPathActsHtml(" in card
    group = _fn(js, "psLibGroupHtml")
    assert 'data-act="ps-lib-new"' in group and "psLibCardHtml(" in group
    # twelve: the list filters as you type and scrolls inside its own box on the desktop
    assert 'data-psi="libq"' in group and "Showing" in group
    assert re.search(r"\.ps-lib-list\s*\{[^}]*overflow-y:\s*auto", css), "the long list scrolls in its own box"
    # a personality used by two personas: named on its card (Banyan and Scout share one in the sample)
    lib = _const(js, "PS_PERSONAS")
    assert len(re.findall(r"personality: 'warm-dry'", lib)) >= 2
    used = _fn(js, "psLibUsedBy")
    assert "usual.personality" in used
    # deleting one that is in use asks first and can be undone
    dele = _fn(js, "psLibDelete")
    _ps_before(dele, "psLibUsedBy(", "S.ps.lib = ", "a personality in use asks before it goes")
    assert "toast(" in dele and "() =>" in dele
    # the persona's Personality row picks from the library and opens it
    prow = _fn(js, "psPersonalityRowHtml")
    # a4 (19:04): the row reads the library through psLibOf, where a project's own personality wins (was S.ps.lib)
    assert 'data-ps-pick="personality"' in prow and "psLibOf()" in prow and 'data-act="ps-lib-open"' in prow
    assert "S.ps.lib" in _fn(js, "psLibOf")
    _ps_before(_fn(js, "psPersonaSecHtml"), "psPersonalityRowHtml(", "psRoleRowHtml(", "Personality, then Role")
    _ps_a2_reach(js, ("lib", "lib-twelve"))


def test_proto_ps_move_roles_offer():
    """Roles that read like personalities: offered, all ticked; moved all at once or not at all; undone in place."""
    js = _ps_js()
    ask = _js_str(js, "PS_MOVE_ASK")
    assert ask.startswith("These read like personalities") and ask.endswith("move them?"), ask
    offer = _fn(js, "psMoveHtml")
    assert "PS_MOVE_ASK" in offer and 'type="checkbox"' in offer and 'data-act="ps-move-go"' in offer
    assert "Not now" in offer
    # every current role is listed and ticked; the built-in jobs are not offered
    cand = _fn(js, "psMoveCandidates")
    assert "PS_ROLES_BUILT" in cand
    start = _fn(js, "psMoveStart")
    assert "= true" in start, "all ticked"
    # no personalities yet: the library says so and shows the offer in the same place
    assert "No personalities yet" in _fn(js, "psLibGroupHtml")
    # all or nothing: a failure part-way changes nothing and names what failed
    run = _fn(js, "psMoveRun")
    _ps_before(run, "mv.fail", "S.ps.lib = ", "a failure is found before anything is written")
    assert "Nothing was moved" in run
    # the old list is kept as a backup and the move is undone from the same screen
    assert "kept as a backup" in offer and 'data-act="ps-move-undo"' in offer
    undo = _fn(js, "psMoveUndo")
    assert "mv.was" in undo and "'undone'" in undo
    assert "'undone'" in offer and 'data-act="ps-move-go"' in offer, "after Undo the offer can be run again"
    # a seat or a chat that used a moved role keeps it, now as its personality
    assert "personality: " in run and "role: ''" in run
    _ps_a2_reach(js, ("move-offer", "move-done", "move-undone", "move-failed"))


def test_proto_ps_part_sharing():
    """Soul, Dreams, Personality and Diary: Own, Shared with <persona> or Copy of <persona>, each on its own row."""
    js = _ps_js()
    assert re.findall(r"id: '(\w+)'", _const(js, "PS_PARTS")) == ["soul", "dreams", "personality", "diary"]
    words = _fn(js, "psSrcWords")
    for w in ("'Own'", "`Shared with ${", "`Copy of ${"):
        assert w in words, w
    pick = _fn(js, "psSrcPickHtml")
    assert "x.id !== p.id" in pick, "a persona is never offered as its own source"
    assert "data-ps-src=" in pick
    for fn in ("psFileRowHtml", "psDiaryRowHtml", "psPersonalityRowHtml"):
        assert "psSrc" in "".join(_ps_reach(js, fn).values()), "%s has no source line" % fn
    # a shared part reads and writes the source's file: one file, so an edit shows in both
    home = _fn(js, "psHomeOf")
    assert "'shared'" in home
    write = _fn(js, "psFileWrite")
    _ps_before(write, "psHomeOf(", "p.files[fid] = ", "a shared part is written in its source's file")
    # its source was deleted: said so, with Make it its own
    gone = _fn(js, "psSrcGoneHtml")
    assert "was deleted" in gone and 'data-act="ps-part-own"' in gone and "Make it its own" in gone
    # Make it its own, with Undo back to shared; a copy that fails leaves the part as it was and names the error
    own = _fn(js, "psPartOwn")
    _ps_before(own, "Not copied", "p.src[fid] = ", "a failed copy changes nothing")
    assert "toast(" in own and "() =>" in own and "k: 'copy'" in own
    # two seats writing one shared Dreams: both kept, one after the other, each tagged with its writer
    two = _fn(js, "psDreamsAppend")
    assert "Added by" in two and "psSectionSet(" in two
    assert "both" in _fn(js, "psTwoHtml").lower()
    _ps_a2_reach(js, ("parts", "part-own", "part-source-gone", "two-writers", "copy-fails"))


def test_proto_ps_new_copy_from():
    """New persona: Start blank or Copy from; Duplicate on a persona's row; Soul and Dreams copied, Diary empty."""
    js = _ps_js()
    page = _fn(js, "psNewHtml")
    assert "Start blank" in _const(js, "PS_TEMPLATES") and "Copy from" in page
    assert "Soul and Dreams" in page and "Diary starts empty" in page and "usual setup" in page
    # the default choices for a copy: Soul and Dreams copied, the diary its own and empty -- never a link
    plan = _fn(js, "psCopyPlan")
    assert "soul: 'copy'" in plan and "dreams: 'copy'" in plan and "diary: 'own'" in plan
    assert "shared" not in plan, "a copy or a Duplicate never links a part, even of a shared persona"
    make = _fn(js, "psPersonaCreate")
    assert "psCopyPlan(" in make or "n.parts" in make
    assert "psText(" in make, "a copy reads the words the source shows, shared or not"
    assert "usual: clone(" in make, "the usual setup comes along"
    # Duplicate sits on the persona's row and opens New with Copy from filled in
    assert 'data-act="ps-dup"' in _fn(js, "psPersonaRowHtml")
    dup = _fn(js, "psDupStart")
    assert "tpl: 'copy'" in dup and "copy" in dup
    # a name already taken is said as it is typed, before Create
    taken = _fn(js, "psNameTaken")
    assert "already have a persona named" in taken
    assert "psNameTaken(" in _const(js, "PS_FIELDS") and "psNameTaken(" in make
    # Used by: the seats and the chats that use it
    used = _fn(js, "psUsedWords")
    assert "Used by: " in used and " seat" in used and " chats" in used
    assert "psUsedWords(" in _fn(js, "psPersonaRowHtml")
    _ps_a2_reach(js, ("new-copy", "new-taken", "duplicate", "dup-shared", "used-by"))


def test_proto_ps_a2_header_lists_states():
    """The header comment's parts list names part a2 and every state it adds."""
    head = _page()[:14000]
    i = head.find("Part ps, a2")
    assert i > 0, "the header names part a2"
    para = head[i:head.find("-->", i)]
    for s in PS_A2_STATES:
        assert s in para, s
    assert not PS_OLD_WORDS.search(para)


# ---------------------------------------------------------------- part a3: the page loads its style and one file per part

PARTS_DIR = PAGE.with_suffix("")
SPLIT_FILE_MAX = 512 * 1024  # each file, counted as a CRLF checkout counts it; the commit ceiling is 1 MB


def _crlf_size(path):
    data = path.read_bytes()
    return len(data) + data.count(b"\n") - data.count(b"\r\n")


def _unlinked(page):
    """Files in the page's parts folder that the page does not link (they would never load)."""
    folder = page.with_suffix("")
    linked = set(_assemble(page)[1])
    if not folder.is_dir():
        return []
    return sorted("%s/%s" % (folder.name, f.name) for f in folder.iterdir()
                  if "%s/%s" % (folder.name, f.name) not in linked)


def _top_names(js):
    """Names declared at the top level of one script file."""
    return re.findall(r"^(?:const|let|var|class|(?:async\s+)?function\*?)\s+([A-Za-z_$][\w$]*)", js, re.M)


def _split_js():
    linked = _assemble(PAGE)[1]
    return [(rel, (PAGE.parent / rel).read_text(encoding="utf-8")) for rel in linked if rel.endswith(".js")]


def test_proto_split_page_links_its_parts():
    raw = PAGE.read_text(encoding="utf-8")
    linked = _assemble(PAGE)[1]
    assert PARTS_DIR.is_dir(), "the parts folder sits beside the page, named after it"
    assert linked and linked[0] == PARTS_DIR.name + "/style.css", "the style loads first"
    js = [r for r in linked if r.endswith(".js")]
    assert len(js) >= 10, "one file per part, the shared helpers first"
    assert js[0].endswith("-helpers.js") and js[-1].endswith("-start.js"), "helpers load first, the start last"
    for rel in linked:
        assert re.fullmatch(re.escape(PARTS_DIR.name) + r"/[a-z0-9-]+\.(css|js)", rel), \
            "%s: every load is a plain relative path into the parts folder, so the page works from disk" % rel
    assert [r.split("/")[1] for r in js] == sorted(r.split("/")[1] for r in js), \
        "the folder lists the parts in the order the page loads them"
    assert raw.find('href="%s"' % linked[0]) < raw.find("</head>") < raw.find('src="%s"' % js[0]), \
        "the style in the head, the parts at the end of the body as the one script was"
    assert not re.search(r"<style\b", raw), "the style lives in style.css"
    inline = re.findall(r"<script>(.*?)</script>", raw, re.S)
    assert len(inline) == 1 and len(inline[0]) < 2000, "only the small loader stays in the page"


def test_proto_split_every_file_in_the_folder_is_linked():
    assert _unlinked(PAGE) == [], "in the parts folder but not linked from the page, so it never loads"


def test_proto_split_files_stay_under_the_ceiling():
    files = [PAGE] + [PAGE.parent / rel for rel in _assemble(PAGE)[1]]
    big = ["%s: %d bytes" % (f.name, _crlf_size(f)) for f in files if _crlf_size(f) >= SPLIT_FILE_MAX]
    assert big == [], "every file stays under 512 KB, so the next parts have room"


def test_proto_split_each_part_strict_and_one_name_once():
    seen = {}
    dup = []
    for rel, js in _split_js():
        assert js.startswith("'use strict';\n"), "%s: each part runs in strict mode, as the one script did" % rel
        for name in _top_names(js):
            if name in seen:
                dup.append("%s in %s and %s" % (name, seen[name], rel))
            seen[name] = rel
    assert dup == [], "two parts define one name"


def test_proto_split_missing_file_is_named():
    raw = PAGE.read_text(encoding="utf-8")
    loader = re.search(r"<script>(.*?)</script>", raw, re.S)
    assert loader and loader.start() < raw.find('<link rel="stylesheet" href="%s/' % PARTS_DIR.name), \
        "the loader is in place before the first file loads"
    body = loader.group(1)
    assert "addEventListener('error'" in body and "}, true)" in body, "it hears a file that fails to load"
    assert "getAttribute('src')" in body and "getAttribute('href')" in body, "it names the file, script or style"
    assert "role', 'alert'" in body and "could not load" in body, "a plain line says which file is missing"
    start = _split_js()[-1][1]
    assert "const protoReady = !(window.protoMissing && window.protoMissing.length);" in start
    assert "if (protoReady) init();" in start, "the start does not draw a half page over the line"
    assert len(re.findall(r"\binit\(\)", _script())) == 2, "init is defined once and called only there"


def test_checkers_catch_bad_split_samples(tmp_path):
    page = tmp_path / "proto.html"
    folder = tmp_path / "proto"
    folder.mkdir()
    (folder / "01-helpers.js").write_text("'use strict';\nconst a = 1;\n", encoding="utf-8")
    (folder / "02-stray.js").write_text("'use strict';\n", encoding="utf-8")
    page.write_text('<body><script src="proto/01-helpers.js"></script></body>', encoding="utf-8")
    text, linked = _assemble(page)
    assert linked == ["proto/01-helpers.js"] and "const a = 1;" in text and "src=" not in text
    assert _unlinked(page) == ["proto/02-stray.js"], "an unlinked file is named"
    page.write_text('<body><script src="proto/03-gone.js"></script></body>', encoding="utf-8")
    try:
        _assemble(page)
    except AssertionError as e:
        assert "proto/03-gone.js" in str(e), "a missing file is named"
    else:
        raise AssertionError("a linked file that is missing must fail")
    assert _top_names("const $ = 1;\nfunction go() {}\n  const inner = 2;\nclass K {}\n") == ["$", "go", "K"]
    page.write_text('<script src="https://example.com/x.js"></script>', encoding="utf-8")
    assert _assemble(page) == ('<script src="https://example.com/x.js"></script>', []), "a remote file is left for the host test"


def test_proto_ps_phone_toast_beside_the_panel():
    """On the phone the toast is a full-width bar; over an open sheet the sheet's body ends above it (a2's
    usual-setup-390 shot: it covered the rows it named)."""
    css, js = _style(), _script()
    rule = re.search(r'\.frame\[data-form="phone"\] \.toast \{([^}]*)\}', css)
    assert rule, "the phone has its own toast rule"
    r = rule.group(1)
    for decl in ("left: var(--s-3)", "right: var(--s-3)", "transform: none", "max-width: none"):
        assert decl in r, "%s: the bar spans the phone, never half of it" % decl
    room = re.search(r'\.frame\[data-form="phone"\]:has\(#toast:not\(\[hidden\]\)\) #sheet:not\(\[hidden\]\) \.sheet-b \{([^}]*)\}', css)
    assert room and "margin-bottom: var(--toast-room" in room.group(1), "an open sheet's rows end above the toast"
    assert re.search(r'\.frame\[data-form="phone"\] \.toast button \{[^}]*min-height: 44px', css), "Undo is one tap"
    show = _fn(js, "toast")
    assert "--toast-room" in show and "offsetHeight" in show, "the room is the toast's own height"
    assert "\n  room();" in show and "new ResizeObserver(room)" in show, "measured on show and again when its size changes"


# ---------------------------------------------------------------- part ps, a4: the LA's 18:44-19:04 asks drawn
# Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md, "The LA, 2026-12-03 18:44"
# (seat order is back), "19:00" and "19:02" (Open on every part, in the IDE's own editor; built-in roles read only),
# "19:04" (where every persona file lives, Show in folder, Copy path) and "Inputs and their classes (part a4)".

PS_A4_STATES = ("seat-order", "seat-drag", "seat-one", "seat-twenty", "seat-undone", "open-shared", "open-outside",
                "open-missing", "role-builtin", "role-copy", "role-copy-2", "role-deleted", "places", "places-gone",
                "places-moved", "place-project", "place-keep")


def _ps_a4_reach(js, ids):
    """Each a4 state is in the Demo list, psDemo does something for it, and the header's a4 paragraph names it."""
    _ps_a2_reach(js, ids)
    head = _page()[:16000]
    i = head.find("Part ps, a4")
    assert i > 0, "the header names part a4"
    para = head[i:head.find("-->", i)]
    for s in ids:
        assert s in para, "the header's a4 paragraph lacks %s" % s
    assert not PS_OLD_WORDS.search(para)


def test_proto_seat_order():
    """Seats reorder: drag on the desktop, Move up / Move down on every card (keyboard and touch), kept, with Undo."""
    full = _script()
    js, css = _ps_js(full), _ps_css()
    card = _fn(js, "psSeatCardHtml")
    # Move up and Move down on every card, named for the seat; off at the ends, so one seat has both off
    assert card.count('data-act="ps-seat-move"') == 2 and 'data-d="-1"' in card and 'data-d="1"' in card
    assert "Move ${esc(e.name)} up" in card and "Move ${esc(e.name)} down" in card
    assert "i === 0" in card and "i === n - 1" in card
    assert "Already at the top" in card and "Already at the bottom" in card
    # the desktop drags a card by its grip; the phone never starts a drag (its buttons do the same)
    assert "draggable=" in card and "S.form === 'desktop'" in card
    # a move saves the order for the next visit and says what moved; Undo puts it back and saves that too
    mv = _fn(js, "psSeatMove")
    assert "psOrderSave()" in mv.split("toast(")[0], "the new order is saved before it is announced"
    assert "toast(" in mv and "`Moved ${e.name} ${" in mv
    assert "psOrderSave()" in mv.split("() =>", 1)[1], "Undo saves the old order back"
    assert "already at the top" in mv and "already at the bottom" in mv, "a move past the end says so, changes nothing"
    assert "New chats start on" in mv, "a move that changes the first seat says new chats start there now"
    assert "storeSet('psorder'" in _fn(js, "psOrderSave")
    load = _fn(js, "psOrderApply")
    assert "storeGet('psorder')" in load
    assert "JSON.parse(" in load and "catch" in load, "a torn saved order is ignored, never a crash"
    assert "psOrderApply()" in _fn(js, "psEntriesBack"), "a Demo pick keeps the person's order"
    assert "psOrderApply()" in js[js.rfind("(() => {"):], "the saved order is read when the page opens"
    # the drag: the card lifts, a line shows where it lands, the drop is the same move as the buttons
    assert re.search(r"addEventListener\('dragstart'.*?\.ps-card", js, re.S)
    assert re.search(r"addEventListener\('drop'.*?psSeatMove\(", js, re.S)
    assert re.search(r'\.ps-card\[data-drop="before"\]', css) and re.search(r'\.ps-card\[data-drop="after"\]', css)
    # one tap each on the phone
    phone = " ".join(sel for sel, _b in re.findall(r"([^{}]+)\{([^{}]*min-height:\s*var\(--tap\)[^{}]*)\}", css))
    assert ".ps-mv" in phone
    _ps_a4_reach(js, ("seat-order", "seat-drag", "seat-one", "seat-twenty", "seat-undone"))


def test_proto_ps_open_buttons():
    """Soul, Dreams, Personality, Role and Diary each have Open: the .md in the IDE's own editor, under a Personas root."""
    full = _script()
    js = _ps_js(full)
    acts = _fn(js, "psPathActsHtml")
    for w in ('data-act="ps-file-open"', ">Open<", 'data-act="ps-reveal"', "Show in folder", 'data-act="ps-copy-path"',
              "Copy path"):
        assert w in acts, w
    for fn in ("psFileRowHtml", "psPersonalityRowHtml", "psRoleRowHtml", "psDiaryRowHtml"):
        assert "psPathActsHtml(" in _fn(js, fn), "%s has no Open" % fn
    # no in-panel text editors remain: the panel picks, the editor edits
    for gone in ("function psEditorHtml", "function psSyncEditor", "function psEdSave", "data-ps-ed", "<textarea"):
        assert gone not in js, gone
    # Open goes to the IDE's own editor tab, the file revealed in the Files panel under its Personas root
    op = _fn(js, "psOpenRef")
    for w in ("psFilesSync()", "openFile(", "S.fSide = true", "S.fView = 'explorer'"):
        assert w in op, w
    assert "psExplorerHtml(" in _fn(full, "explorerHtml") and "psRootWord(" in _fn(js, "psExplorerHtml")
    assert "'Personas'" in _fn(js, "psRootWord")
    assert "f.ps" in _fn(full, "childrenOf"), "persona files never show inside the project's own tree"
    assert "f.ps" in _fn(full, "scmChanges"), "files outside the project are not the project's changes"
    # a save in the editor writes the persona's file; a refused write keeps the words, Not saved, with Retry
    fin = _fn(full, "finishSave")
    _ps_before(fin, "psEditorWrite(", "S.fDisk[path] = text", "the persona file is written before the editor says saved")
    assert "st: 'failed'" in fin.split("psEditorWrite(")[1]
    assert "psFileWrite(" in _fn(js, "psEditorWrite")
    # a shared part opens its source's one file and says so above it, on the desktop and the phone
    assert "psHomeOf(" in op
    note = _fn(js, "psEditorNoteHtml")
    assert "Shared with" in note and "edits show for" in note
    assert "psEditorNoteHtml(" in _fn(full, "renderFiles") and "psEditorNoteHtml(" in _fn(full, "phoneEditorHtml")
    # a part with no file yet: Open makes it empty and opens it, with Undo
    assert "Made an empty" in op and "() =>" in op
    # changed outside, or by the AI, while the person has unsaved words: the editor's own outside-change bar
    sync = _fn(js, "psFilesSync")
    assert "S.fConflict[" in sync and "S.fDirty[" in sync
    # the phone has no file manager to show a folder in
    assert "S.form === 'phone'" in acts
    _ps_a4_reach(js, ("open-shared", "open-outside", "open-missing"))
    demo = _fn(js, "psDemo")
    for s in ("editor", "save-fails", "ai-while-editing"):
        assert "'%s'" % s in demo, s


def test_proto_ps_builtin_roles_read_only():
    """The four built-in roles open read only with one button, Duplicate to edit; the person's own stay editable."""
    full = _script()
    js = _ps_js(full)
    nodes = _fn(js, "psNodes")
    assert "ro: !!ro" in nodes, "a file node carries the read-only flag it was given"
    built = [ln for ln in nodes.splitlines() if "PS_BUILT_HOME}/" in ln and "built: true" in ln]
    assert built and built[0].rstrip().endswith(", true));"), "a built-in role's file is added read only"
    assert "readonly" in _fn(full, "fileEditorHtml") and "f.ro" in _fn(full, "fileEditorHtml")
    for fn in ("editorBarHtml", "phoneEditorBarHtml"):
        assert "f.ro" in _fn(full, fn), "%s offers Save on a read-only file" % fn
    write = _fn(js, "psEditorWrite")
    assert "read only" in write, "a write to a built-in role is refused, never applied"
    note = _fn(js, "psEditorNoteHtml")
    assert "Built-in role — read only" in note and 'data-act="ps-role-dup"' in note and "Duplicate to edit" in note
    # Duplicate to edit: "<Role> (my copy)", then "(my copy 2)" when that is taken; opens the copy, editable
    dup = _fn(js, "psRoleDup")
    assert "(my copy)" in dup and "(my copy ${" in dup
    _ps_before(dup, "S.ps.roles = ", "psOpenRef({ k: 'role', id: name })", "the copy exists before it opens")
    assert "psOpenRef({ k: 'role', id: r.id" not in dup, "the built-in itself never opens editable"
    # and offers to use it in this chat
    assert 'data-act="ps-role-use"' in note and "Use it in this chat" in note
    assert "psSet(" in _fn(js, "psRoleUse")
    # the person's own roles: Open, and Delete with Undo; a built-in has no Delete
    lst = _fn(js, "psRolesListHtml")
    assert "psPathActsHtml(" in lst and 'data-act="ps-role-del"' in lst and "!r.built" in lst
    assert "psRolesListHtml(psRolesItems())" in _fn(full, "wideHtml")
    dele = _fn(js, "psRoleDelete")
    assert "toast(" in dele and "() =>" in dele
    assert "r.built" in dele, "a built-in role cannot be deleted"
    _ps_a4_reach(js, ("role-builtin", "role-copy", "role-copy-2", "role-deleted"))


def test_proto_ps_file_places():
    """Where your personas live: the person's folder (never the IDE's), a project's .hyperrelay, each with its three."""
    full = _script()
    js = _ps_js(full)
    assert _js_str(js, "PS_ROOT") == "~/HyperRelay"
    ident = _fn(js, "psIdentityHtml")
    _ps_before(ident, "psPlacesHtml(", "psPersonasGroupHtml(", "where the files live comes first")
    places = "".join(_ps_reach(js, "psPlacesHtml").values())
    for w in ("Where your personas live", "psPathActsHtml(", 'data-act="ps-root-change"', ".hyperrelay",
              "Built-in roles", "read only"):
        assert w in places, w
    # the folder no longer exists: named, with Choose another; nothing new is made in its place
    gone = _fn(js, "psPlacesGoneHtml")
    assert "Choose another" in gone and "S.ps.root" in gone and "Try again" in gone
    # moved in Settings: every path shown is the new one; a refused folder changes nothing; Undo
    mv = _fn(js, "psRootMove")
    _ps_before(mv, "psPathCheck(", "S.ps.root = ", "a refused folder changes nothing")
    assert "p.folder = " in mv and "toast(" in mv and "() =>" in mv
    for fn in ("psLibGroupHtml", "psBaseRowHtml", "psNewHtml", "psPersonaCreate"):
        assert "psAt(" in _fn(js, fn), "%s shows a path that does not follow a move" % fn
    # a project file with the same name wins inside that project and says "This project"
    assert "psProjOn()" in _fn(js, "psRoles") and "psProjOn()" in _fn(js, "psLibOf")
    for fn in ("psRoleRowHtml", "psPersonalityRowHtml"):
        assert "This project" in "".join(_ps_reach(js, fn).values()), fn
    # kept with a project only on purpose, with the warning that its diary goes with the project's git
    assert "Keep this persona with" in "".join(_ps_reach(js, "psPersonasGroupHtml").values())
    keep = _fn(js, "psKeepHtml")
    assert "diary" in keep and "git" in keep
    do = _fn(js, "psKeepDo")
    assert "toast(" in do and "() =>" in do
    _ps_a4_reach(js, ("places", "places-gone", "places-moved", "place-project", "place-keep"))
