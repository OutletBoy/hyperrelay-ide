"""aimakeup part c -- the makeup_write question card and result card (C3, C4).

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
pytest drives node (node --test) the way tests/test_cardrevert.py does; a missing node
is a FAILURE, not a skip. The layout at 390 px and 1280 px is read from the card's own
stylesheet: the rules that apply at each width decide one column or two.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CSS = REPO_ROOT / "js" / "components" / "rebuild-approval-card.css"


def _node() -> str:
    node = shutil.which("node")
    assert node, "node is not on PATH, so the card tests cannot run. Missing node is a FAILURE, not a skip."
    return node


def _run_node_mjs(tmp_path: Path, name: str, script_body: str) -> str:
    script_path = tmp_path / name
    script_path.write_text(script_body, encoding="utf-8")
    done = subprocess.run(
        [_node(), "--test", str(script_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, cwd=str(REPO_ROOT), env=dict(os.environ),
    )
    out = done.stdout + done.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert done.returncode == 0, f"node --test failed: {failing}\n{out[-4000:]}"
    assert re.search(r"^# fail 0$", out, flags=re.M), out[-2000:]
    assert re.search(r"^# skipped 0$", out, flags=re.M), out[-2000:]
    return out


_PREAMBLE = r"""
import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const REPO_ROOT = __REPO_ROOT__;
function modUrl(rel) { return pathToFileURL(path.join(REPO_ROOT, rel)).href; }

globalThis.window = {};
globalThis.document = {
    getElementById() { return null; },          // no wiring: the card's HTML is the subject
    createElement(tag) {
        const attrs = new Map();
        return {
            tagName: String(tag).toUpperCase(), className: '', style: {}, innerHTML: '',
            children: [],
            setAttribute(k, v) { attrs.set(k, String(v)); },
            getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
            appendChild(c) { this.children.push(c); return c; },
        };
    },
};

function renderCard(eventData) {
    const container = { html: '', insertAdjacentHTML(_pos, html) { this.html += html; } };
    return import(modUrl('js/components/rebuild-approval-card.js')).then((m) => {
        m.renderApprovalCard(eventData, container);
        return container.html;
    });
}

function makeupEvent(context, toolName = 'makeup_write') {
    return {
        session_id: 's1', tool_use_id: 'tu1', tool_name: toolName,
        input: { action: 'edit_soul', text: 'ignored by the makeup view' }, context,
    };
}
"""


def _script(body: str) -> str:
    return _PREAMBLE.replace("__REPO_ROOT__", json.dumps(str(REPO_ROOT))) + body


def test_card_before_after_render(tmp_path: Path) -> None:
    _run_node_mjs(tmp_path, "makeup_card_render.mjs", _script(r"""
test('soul: both panes, plain headings, the whole texts, no JSON view', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'soul', action: 'edit_soul', name: '', before: 'Old soul line.', after: 'New soul line.' }));
    assert.match(html, /class="rac-payload rac-payload-makeup"/);
    assert.match(html, /rac-makeup-before/);
    assert.match(html, /rac-makeup-after/);
    assert.ok(html.includes('Its soul now'));
    assert.ok(html.includes('Its soul after this change'));
    assert.ok(html.includes('Old soul line.') && html.includes('New soul line.'));
    assert.ok(html.includes('The AI wants to rewrite its soul.'));
    assert.ok(!html.includes('rac-json'));
    assert.ok(!html.includes('ignored by the makeup view'));
    assert.match(html, /<pre class="rac-makeup-text" tabindex="0" role="region" aria-label="Its soul now">/);
});

test('dreams: their own headings', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'dreams', action: 'edit_dreams', name: '', before: 'A', after: 'B' }));
    assert.ok(html.includes('Its dreams now') && html.includes('Its dreams after this change'));
});

test('empty before, and an after that clears the document', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'soul', action: 'edit_soul', name: '', before: '', after: '' }));
    assert.ok(html.includes('(empty)'));
    assert.ok(html.includes('(empty: this change clears it)'));
});

test('a personality add shows only the after pane', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'personality', action: 'add_personality', name: 'Calm coach', before: null,
          after: 'Name: Calm coach\n\nBreathe.' }));
    assert.ok(html.includes('The new personality'));
    assert.ok(html.includes('The AI wants to add the personality Calm coach to the library.'));
    assert.ok(!html.includes('rac-makeup-before'));
    assert.match(html, /rac-makeup-panes rac-makeup-single/);
});

test('a personality update shows both', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'personality', action: 'update_personality', name: 'Straight talker',
          before: 'Name: Straight talker\n\nOld.', after: 'Name: Straight talker\n\nNew.' }));
    assert.ok(html.includes('The personality now') && html.includes('The personality after this change'));
});
"""))


def test_card_escapes_script_in_both_panes(tmp_path: Path) -> None:
    _run_node_mjs(tmp_path, "makeup_card_escape.mjs", _script(r"""
test('<script> in before and after is text, never markup', async () => {
    const html = await renderCard(makeupEvent({
        kind: 'soul', action: 'edit_soul', name: '<b>x</b>',
        before: '<script>alert(1)</script>', after: '<img src=x onerror=alert(2)>"quoted"' }));
    assert.ok(!html.includes('<script>'));
    assert.ok(!html.includes('<img'));
    assert.equal((html.match(/&lt;script&gt;alert\(1\)&lt;\/script&gt;/g) || []).length, 1);
    assert.ok(html.includes('&lt;img src=x onerror=alert(2)&gt;&quot;quoted&quot;'));
});

test('a personality name with markup is escaped in the lead', async () => {
    const html = await renderCard(makeupEvent({
        kind: 'personality', action: 'add_personality', name: '<i>Calm</i>', before: null,
        after: 'Name: <i>Calm</i>' }));
    assert.ok(!html.includes('<i>Calm</i>'));
    assert.ok(html.includes('&lt;i&gt;Calm&lt;/i&gt;'));
});
"""))


def test_card_no_context_falls_back_to_json(tmp_path: Path) -> None:
    _run_node_mjs(tmp_path, "makeup_card_fallback.mjs", _script(r"""
for (const [label, ev] of [
    ['no context', makeupEvent(null)],
    ['context missing', (() => { const e = makeupEvent(undefined); delete e.context; return e; })()],
    ['unknown kind', makeupEvent({ kind: 'role', before: 'a', after: 'b' })],
    ['after not text', makeupEvent({ kind: 'soul', before: 'a', after: 12 })],
    ['another tool with a context', makeupEvent({ kind: 'soul', before: 'a', after: 'b' }, 'file_write')],
]) {
    test('JSON view: ' + label, async () => {
        const html = await renderCard(ev);
        assert.ok(html.includes('rac-json'), label);
        assert.ok(!html.includes('rac-makeup'), label);
        assert.match(html, /class="rac-payload"/);
    });
}
"""))


# -- the layout, read from the stylesheet --------------------------------------

def _rules(css: str) -> list[tuple[float | None, str, str]]:
    """(max_width or None, selector, body) for every plain rule and every rule inside an
    ``@media (max-width: N px)`` block."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out: list[tuple[float | None, str, str]] = []
    pos = 0
    media = re.compile(r"@media\s*\(max-width:\s*([\d.]+)px\)\s*\{")
    while pos < len(css):
        m = media.search(css, pos)
        chunk_end = m.start() if m else len(css)
        out += [(None, s.strip(), b) for s, b in re.findall(r"([^{}@]+)\{([^{}]*)\}", css[pos:chunk_end])]
        if not m:
            break
        depth, i = 1, m.end()
        while depth and i < len(css):
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        inner = css[m.end():i - 1]
        out += [(float(m.group(1)), s.strip(), b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", inner)]
        pos = i
    return out


def _columns_at(width: int, selector: str = ".rac-makeup-panes") -> str:
    value = ""
    for max_w, sel, body in _rules(CSS.read_text(encoding="utf-8")):
        if selector not in [s.strip() for s in sel.split(",")]:
            continue
        if max_w is not None and width > max_w:
            continue
        m = re.search(r"grid-template-columns:\s*([^;]+);", body)
        if m:
            value = m.group(1).strip()
    return value


def test_card_panes_stack_below_720px(tmp_path: Path) -> None:
    assert _columns_at(1280) == "1fr 1fr"          # desktop: side by side
    assert _columns_at(720) == "1fr 1fr"           # 720 and up: side by side
    assert _columns_at(719) == "1fr"               # below 720: stacked
    assert _columns_at(390) == "1fr"               # a phone: stacked
    assert _columns_at(1280, ".rac-makeup-panes.rac-makeup-single") == "1fr"
    css = re.sub(r"/\*.*?\*/", "", CSS.read_text(encoding="utf-8"), flags=re.S)
    makeup_rules = [b for _w, s, b in _rules(css) if "rac-makeup" in s]
    assert makeup_rules
    for body in makeup_rules:                       # tokens only: no literal colours
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", body), body
    text_rule = [b for w, s, b in _rules(css) if s == ".rac-makeup-text" and w is None][0]
    assert "max-height" in text_rule and "overflow: auto" in text_rule   # each pane scrolls
    # the rendered card carries the class those rules target
    out = _run_node_mjs(tmp_path, "makeup_card_layout.mjs", _script(r"""
test('the panes element carries the stacked-layout class', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'soul', action: 'edit_soul', name: '', before: 'a', after: 'b' }));
    assert.match(html, /<div class="rac-makeup-panes">/);
});
"""))
    assert "# pass 1" in out


# -- the result card -----------------------------------------------------------

def test_result_card_words(tmp_path: Path) -> None:
    _run_node_mjs(tmp_path, "makeup_result_card.mjs", _script(r"""
// toolName is what tool-result-card.js stamps as data-tool-name on every card.
function trcCard(payload, toolName) {
    const attrs = new Map();
    const body = {
        textContent: JSON.stringify(payload), _html: '', children: [],
        set innerHTML(v) { this._html = v; this.children = []; },
        get innerHTML() { return this._html; },
        appendChild(c) { this.children.push(c); return c; },
    };
    if (toolName === undefined) toolName = payload.role_event ? 'role_write' : 'makeup_write';
    return {
        dataset: toolName === null ? {} : { toolName }, body,
        querySelector(sel) { return sel === '.trc-full' ? null : body; },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    };
}

const enhancer = () => import(modUrl('js/components/role-card-enhancer.js'));

test('a soul edit says so in plain words, carries the session for Revert', async () => {
    const { enhanceRoleCard } = await enhancer();
    const card = trcCard({ summary: 'Updated its soul.', session_id: 'sess-9',
        makeup_event: { action: 'edit_soul', kind: 'soul', id: 'mk', name: '' } });
    assert.equal(enhanceRoleCard(card), true);
    assert.equal(card.getAttribute('data-fdc-session-id'), 'sess-9');
    const el = card.body.children[0];
    assert.match(el.className, /makeup-event-card/);
    assert.ok(el.innerHTML.includes('Updated its soul'));
    assert.ok(el.innerHTML.includes('Revert the turn to take it back.'));
    assert.equal(enhanceRoleCard(card), false);                      // idempotent
    assert.equal(card.body.children.length, 1);
});

test('dreams, and a personality named with its name, escaped', async () => {
    const { enhanceRoleCard } = await enhancer();
    const dreams = trcCard({ session_id: 's', makeup_event: { action: 'edit_dreams', kind: 'dreams' } });
    enhanceRoleCard(dreams);
    assert.ok(dreams.body.children[0].innerHTML.includes('Updated its dreams'));
    const added = trcCard({ session_id: 's', makeup_event:
        { action: 'add_personality', kind: 'personality', id: 'calm', name: 'Calm coach' } });
    enhanceRoleCard(added);
    assert.ok(added.body.children[0].innerHTML.includes('Added the personality Calm coach'));
    const sly = trcCard({ session_id: 's', makeup_event:
        { action: 'update_personality', kind: 'personality', id: 'x', name: '<img src=x>' } });
    enhanceRoleCard(sly);
    const html = sly.body.children[0].innerHTML;
    assert.ok(html.includes('Updated the personality &lt;img src=x&gt;') && !html.includes('<img'));
});

test('neighbours: a role payload is still a role card, a plain result is untouched', async () => {
    const { enhanceRoleCard } = await enhancer();
    const role = trcCard({ session_id: 's', role_event: { action: 'create', role_id: 'qa', name: 'QA' } });
    assert.equal(enhanceRoleCard(role), true);
    assert.ok(!/makeup-event-card/.test(role.body.children[0].className));
    assert.ok(role.body.children[0].innerHTML.includes('Role created successfully'));
    const plain = trcCard({ summary: 'nothing special' });
    assert.equal(enhanceRoleCard(plain), false);
});

test('only a real makeup_write result is a soul card: a bash card with its JSON stays bash', async () => {
    const { enhanceRoleCard } = await enhancer();
    const fake = { summary: 'Updated its soul.', session_id: 'sess-x',
        makeup_event: { action: 'edit_soul', kind: 'soul' } };
    for (const name of ['bash', 'powershell', 'web_fetch', 'role_write', '', null]) {
        const card = trcCard(fake, name);
        assert.equal(enhanceRoleCard(card), false, String(name));
        assert.equal(card.body.children.length, 0, String(name));
        assert.equal(card.getAttribute('data-fdc-session-id'), null, String(name));
        assert.equal(card.dataset.makeupCardMounted, undefined, String(name));
    }
    const fakeRole = { session_id: 's', role_event: { action: 'delete', role_id: 'qa' } };
    for (const name of ['bash', 'makeup_write', null]) {
        const card = trcCard(fakeRole, name);
        assert.equal(enhanceRoleCard(card), false, String(name));
        assert.equal(card.dataset.roleCardMounted, undefined, String(name));
    }
    assert.equal(enhanceRoleCard(trcCard(fake, 'makeup_write')), true);   // the real one still mounts
    assert.equal(enhanceRoleCard(trcCard(fakeRole, 'role_write')), true);
});
"""))


# -- persona c1 fix1 (R1): the result card says what happened ----------------------

_RESULT_HARNESS = r"""
import fs from 'node:fs';
function trcCard(payload, toolName = 'makeup_write') {
    const attrs = new Map();
    const body = {
        textContent: JSON.stringify(payload), _html: '', children: [],
        set innerHTML(v) { this._html = v; this.children = []; },
        get innerHTML() { return this._html; },
        appendChild(c) { this.children.push(c); return c; },
    };
    return {
        dataset: { toolName }, body,
        querySelector(sel) { return sel === '.trc-full' ? null : body; },
        setAttribute(k, v) { attrs.set(k, String(v)); },
        getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    };
}
test('render every payload through the real enhancer', async () => {
    const { enhanceRoleCard } = await import(modUrl('js/components/role-card-enhancer.js'));
    const out = PAYLOADS.map((p) => {
        const card = trcCard(p);
        const mounted = enhanceRoleCard(card);
        return { mounted, html: mounted ? card.body.children[0].innerHTML : '' };
    });
    fs.writeFileSync(OUT, JSON.stringify(out));
});
"""


def _text_of(html: str, cls: str) -> tuple[str, str]:
    """(the plain text, the style) of the element with class *cls* in the card's HTML."""
    import html as _html
    m = re.search(r'<div class="' + cls + r'" style="([^"]*)">(.*?)</div>', html, flags=re.S)
    assert m, (cls, html)
    return _html.unescape(re.sub(r"<[^>]+>", "", m.group(2))), m.group(1)


def render_results(tmp_path: Path, payloads: list[dict]) -> list[dict]:
    """Each makeup_write result payload rendered by the real role-card-enhancer.js:
    [{"title", "note", "title_style", "html"}] -- the words the person reads."""
    out = tmp_path / "rendered.json"
    body = ("const PAYLOADS = " + json.dumps(payloads) + ";\nconst OUT = "
            + json.dumps(str(out)) + ";\n" + _RESULT_HARNESS)
    _run_node_mjs(tmp_path, "result_cards.mjs", _script(body))
    cards = []
    for item in json.loads(out.read_text(encoding="utf-8")):
        assert item["mounted"], item
        title, style = _text_of(item["html"], "makeup-event-title")
        note, _s = _text_of(item["html"], "makeup-event-note")
        cards.append({"title": title, "note": note, "title_style": style, "html": item["html"]})
    return cards


def _ev(change: str | None, kind: str, name: str = "", **more) -> dict:
    action = {"soul": "edit_soul", "dreams": "edit_dreams"}.get(kind, change or "")
    evt = {"action": action, "kind": kind, "id": "x", "name": name, **more}
    if change is not None:
        evt["change"] = change
    return {"summary": "the model's words, never the card's", "session_id": "s",
            "makeup_event": evt}


def test_pcf_card_words_every_change(tmp_path: Path) -> None:
    """Every change has its own sentence with the part's title, and the Undo hint."""
    cases = [
        (_ev("add_section", "dreams", "Learn Rust"), "Added the dream 'Learn Rust'."),
        (_ev("add_section", "soul", "Patience"), "Added the part 'Patience' to its soul."),
        (_ev("edit_section", "dreams", "Learn Rust"), "Changed the dream 'Learn Rust'."),
        (_ev("edit_section", "soul", ""), "Changed the opening of its soul."),
        (_ev("edit_section", "dreams", "Learn Rust", new_name="Learn Go"),
         "Renamed the dream 'Learn Rust' to 'Learn Go'."),
        (_ev("delete_section", "dreams", "Learn Rust"), "Removed the dream 'Learn Rust'."),
        (_ev("delete_section", "soul", "Patience"), "Removed the part 'Patience' of its soul."),
        (_ev("replace", "dreams"), "Rewrote its dreams."),
        (_ev("replace", "soul", empty=True), "Emptied its soul."),
        (_ev("add_personality", "personality", "Calm coach"), "Added the personality 'Calm coach'."),
        (_ev("edit_personality", "personality", "Calm coach"),
         "Changed the personality 'Calm coach'."),
        (_ev("create_persona", "persona", "Scout"), "Made the persona 'Scout'."),
    ]
    cards = render_results(tmp_path, [p for p, _w in cases])
    for (payload, want), card in zip(cases, cards):
        assert card["title"] == want, (payload, card["title"])
        assert "never the card's" not in card["html"]
        if payload["makeup_event"]["change"] == "create_persona":
            assert card["note"] == "Pick it in the Persona panel to use it."
        else:
            assert card["note"] == "Undo: revert the turn to take it back."


def test_pcf_card_delete_personality(tmp_path: Path) -> None:
    """(Mutant: the delete_personality verb removed -> "Changed its make-up".)"""
    [card] = render_results(tmp_path, [_ev("delete_personality", "personality", "Pirate")])
    assert card["title"] == "Moved the personality 'Pirate' to the trash."
    assert card["note"] == "Undo: revert the turn to take it back."
    assert "make-up" not in card["title"]


def test_pcf_card_old_event(tmp_path: Path) -> None:
    """A chat saved before fix1 has no change field: today's words, as they were."""
    cards = render_results(tmp_path, [
        _ev(None, "dreams"), _ev(None, "soul"),
        {"session_id": "s", "makeup_event": {"action": "add_personality",
                                              "kind": "personality", "name": "Calm"}},
        {"session_id": "s", "makeup_event": {"action": "update_personality",
                                              "kind": "personality", "name": "Calm"}},
    ])
    assert [c["title"] for c in cards] == ["Updated its dreams", "Updated its soul",
                                          "Added the personality Calm",
                                          "Updated the personality Calm"]
    assert {c["note"] for c in cards} == {"Revert the turn to take it back."}


def test_pcf_card_unknown_change(tmp_path: Path) -> None:
    """A change this page does not know (a newer server, an older page): one plain
    sentence, never a verb glued to a name."""
    cards = render_results(tmp_path, [
        _ev("merge_sections", "dreams", "Learn Rust"),
        _ev("archive_personality", "personality", "Pirate"),
        {"session_id": "s", "makeup_event": {"action": "delete_personality",
                                              "kind": "personality", "name": "Pirate"}},
        {"session_id": "s", "makeup_event": {"action": "something_new",
                                              "kind": "personality", "name": "Pirate"}},
    ])
    for card in cards[:2]:
        assert card["title"] == "Changed its make-up.", card
        assert card["note"] == "Undo: revert the turn to take it back."
    # an old-style event whose action the page does not know reads plain too
    for card in cards[2:]:
        assert card["title"] == "Changed its make-up", card
        assert "Pirate" not in card["title"]


def test_pcf_card_long_title(tmp_path: Path) -> None:
    """A 200-character title (the heading limit) is shown whole and wraps."""
    long = "L" * 200
    [card] = render_results(tmp_path, [_ev("delete_section", "dreams", long)])
    assert card["title"] == f"Removed the dream '{long}'."
    assert "overflow-wrap:anywhere" in card["title_style"].replace(" ", "")
