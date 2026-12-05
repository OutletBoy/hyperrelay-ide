"""dropoverlay + dropmention -- a dropped file lands in the chat box, where it is dropped.

Plans: docs/PLANS/done/ide-phone/2026-09-22-dropoverlay-dragging-a-model-opens-the-image-drop-screen.md
(the page-wide purple drop screen is gone; the chat composer is the only drop
target) and docs/PLANS/done/ide-phone/2026-09-22-dropmention-a-dropped-file-lands-where-you-drop-it.md
(D1-D7: the outline glows blue, no hint text; the item lands in the gap between
words nearest the pointer, spaced so nothing runs on; an image shows as a
picture, any other file becomes an @-mention of the file).

REAL BROWSER, REAL DRAGS. The roster reorder is a real mouse drag through
Playwright (press, move, release), so the browser itself decides where the
drop lands -- a page-wide cover would swallow it exactly as the LA saw. A file
drag is a browser-level drag carrying a real file on disk, sent through the
DevTools protocol (Input.dispatchDragEvent), so dataTransfer.types really
contains "Files" and the browser's own default for an unhandled file drop is
in play. No drag here is a synthetic dispatchEvent.

Both polarities in every case: the drop that must land lands (the image is in
the composer, the new order holds), and the drop that must be ignored is
(no highlight, no cover, no image, no navigation).

Run: py -m pytest tests/test_composer_image_drop.py -v
"""
import base64
import os
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lib_phone_shell_harness as harness  # noqa: E402

sync_api = pytest.importorskip("playwright.sync_api")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_ROSTER = os.path.join(REPO, "tests", "settings_redesign", "browser-helpers", "sf1c-fake-roster.js")
EVIDENCE = os.environ.get("HR_DROP_EVIDENCE")  # a folder; screenshots only when set

DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}

# A real 1x1 PNG, written to disk so the drag carries a real file.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(scope="module")
def image_file():
    folder = tempfile.mkdtemp(prefix="hr-dropimg-")
    path = os.path.join(folder, "drop-probe.png")
    with open(path, "wb") as handle:
        handle.write(PNG_1X1)
    yield path
    try:
        os.remove(path)
        os.rmdir(folder)
    except OSError:
        pass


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
def chromium():
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # no bundled Chromium on this machine
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


def _open(chromium, server, viewport):
    page = chromium.new_page(viewport=viewport)
    # persona-movefix removed nightred10's stub of /api/persona/move here: the
    # harness starts every server with the persona move off, a record naming
    # another home shows no notice, and the notice no longer covers the chat box.
    page.goto(server.url)
    page.wait_for_function(
        "window.settingsModal !== undefined && document.getElementById('prompt-input') !== null"
        " && typeof window.insertImageAtCursor === 'function'",
        timeout=90000,
    )
    if viewport["width"] <= 600:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=45000)
    # A marker that only survives if the tab never navigates away.
    page.evaluate("window.__dropNoNav = 'still-here'")
    return page


def _shot(page, name):
    if EVIDENCE:
        os.makedirs(EVIDENCE, exist_ok=True)
        page.screenshot(path=os.path.join(EVIDENCE, name))


def _center(page, selector):
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector + " has no box (not rendered)"
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _file_drag(page, path, x, y, drop=True, before_drop=None):
    """A browser-level file drag: enter, hover, then drop (or cancel)."""
    cdp = page.context.new_cdp_session(page)
    data = {"items": [], "files": [path], "dragOperationsMask": 1}
    try:
        cdp.send("Input.dispatchDragEvent", {"type": "dragEnter", "x": x, "y": y, "data": data})
        for _ in range(3):
            cdp.send("Input.dispatchDragEvent", {"type": "dragOver", "x": x, "y": y, "data": data})
            time.sleep(0.05)
        if before_drop:
            before_drop()
        kind = "drop" if drop else "dragCancel"
        cdp.send("Input.dispatchDragEvent", {"type": kind, "x": x, "y": y, "data": data})
    finally:
        cdp.detach()
    time.sleep(0.4)


# What the page shows while a file is dragged: any visible page-wide cover,
# the composer's highlight, and its hint line.
_STATE_JS = """
(function () {
    function shown(n) {
        if (!n) return false;
        var s = getComputedStyle(n);
        if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) return false;
        var r = n.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }
    var cover = Array.prototype.some.call(document.body.querySelectorAll('*'), function (n) {
        var s = getComputedStyle(n);
        if (s.position !== 'fixed' || !shown(n)) return false;
        var r = n.getBoundingClientRect();
        // The Settings window is itself a fixed full-page layer, and its
        // text says "dropdown"; the cover it must not be is the drop screen.
        return r.width >= innerWidth * 0.9 && r.height >= innerHeight * 0.9
            && /drop image/i.test(n.textContent || '');
    });
    var zone = document.querySelector('.composer-input');
    var hint = document.querySelector('.composer-drop-hint');
    return {
        cover: cover,
        zoneActive: !!(zone && zone.hasAttribute('data-drop-active')),
        glow: !!(zone && /59, 130, 246/.test(getComputedStyle(zone).boxShadow || '')),
        hintShown: shown(hint),
        hintText: hint ? (hint.textContent || '').trim() : '',
        images: document.querySelectorAll('#prompt-input img.composer-inline-img').length,
        noNav: window.__dropNoNav === 'still-here'
    };
})()
"""


def _state(page):
    return page.evaluate(_STATE_JS)


def _roster_order(page):
    return page.evaluate(
        "Array.from(document.querySelectorAll('[data-roster-card]'))"
        ".map(function (c) { return c.getAttribute('data-roster-card'); })"
    )


def _open_roster(page, phone):
    page.evaluate(open(FAKE_ROSTER, encoding="utf-8").read())
    if phone:
        page.evaluate(
            "window.PhoneShell.openSheet('settings');"
            " window.SettingsPhoneSheet.showLevelB('model-providers')"
        )
    else:
        page.evaluate("window.settingsModal.open({section: 'model-providers'})")
    page.wait_for_function("document.querySelectorAll('[data-roster-card]').length > 2", timeout=20000)
    time.sleep(0.8)


_SCROLL_TOP_JS = (
    "(function(){var n=document.querySelector('[data-roster-card]').parentElement;"
    "while(n&&!(/(auto|scroll)/.test(getComputedStyle(n).overflowY)"
    "&&n.scrollHeight>n.clientHeight+1))n=n.parentElement;"
    "return (n||document.scrollingElement).scrollTop;})()"
)


def _reorder_by_mouse(page, shot_name, handle=".hr-roster-grip"):
    """Drag the first model onto the third with the real mouse.

    The grip is the drag source at every width (rosterdrag: the roster drags
    by pointer events, not the browser's drag-and-drop, so no drag event ever
    reaches the chat box -- these tests keep proving that).
    """
    before = _roster_order(page)
    grip = page.locator("[data-roster-card] " + handle).first
    # nightred10: aim as a person does, with the card and its landing place
    # both in plain view -- the middle of the three rows centred. Bringing only
    # the grip into view left the third row's middle inside the list's bottom
    # auto-scroll band (roster-sortable.js EDGE_PX) once persona-b2s gave each
    # phone row a second line of Move buttons, so the list scrolled under the
    # resting pointer and the card landed one place further down.
    page.locator("[data-roster-card]").nth(1).evaluate(
        "n => n.scrollIntoView({block: 'center'})")
    scroll_top = page.evaluate(_SCROLL_TOP_JS)
    src = grip.bounding_box()
    dst = page.locator("[data-roster-card]").nth(2).bounding_box()
    sx, sy = src["x"] + src["width"] / 2, src["y"] + src["height"] / 2
    dx, dy = dst["x"] + dst["width"] / 2, dst["y"] + dst["height"] / 2
    page.mouse.move(sx, sy)
    page.mouse.down()
    page.mouse.move(sx + 4, sy + 4, steps=3)
    page.mouse.move(dx, dy, steps=12)
    # A real browser repeats dragover while the pointer rests; Playwright's
    # drag does not, and a release straight after a dragenter into a child
    # element carries no accepted operation (seen at phone width). Two small
    # settling moves, as a hand makes, before the release.
    page.mouse.move(dx + 2, dy + 1)
    page.mouse.move(dx + 3, dy + 2)
    time.sleep(0.3)
    assert page.evaluate(_SCROLL_TOP_JS) == scroll_top, (
        "the drop point sat in the list's auto-scroll band: the list scrolled "
        "under the resting pointer, so this is the aim, not the drop")
    mid = _state(page)
    # What the pointer is really over mid-drag: the target row, not a cover.
    over_row = page.evaluate(
        "(function(x,y){var n=document.elementFromPoint(x,y);"
        "return !!(n && n.closest('[data-roster-card]'));})(%f,%f)" % (dx, dy)
    )
    _shot(page, shot_name)
    page.mouse.up()
    # The reorder saves through /api/agents/manage (answered by the fake).
    # Waited on, never required here: the caller's order assertion is the
    # verdict, after the mid-drag assertions have had their say.
    try:
        page.wait_for_function(
            "window.__sf1cFake && window.__sf1cFake.log.length > 0", timeout=5000
        )
    except sync_api.TimeoutError:
        pass
    time.sleep(0.8)
    return before, _roster_order(page), mid, over_row


# ---------------------------------------------------------------- desktop


def test_roster_reorder_drag_shows_no_drop_screen_and_order_holds(chromium, server):
    page = _open(chromium, server, DESKTOP)
    try:
        page.evaluate("window.setComposerText('keep me as I am')")
        _open_roster(page, phone=False)
        before, after, mid, over_row = _reorder_by_mouse(page, "after--desktop-roster-reorder-mid.png")
        # dropmention D7: a roster reorder does nothing to the composer.
        assert _composer(page) == "keep me as I am"
        assert mid["cover"] is False, "a page-wide drop screen opened during a model reorder"
        assert mid["zoneActive"] is False and mid["hintShown"] is False
        assert over_row is True, "something covered the model list mid-drag"
        # Positive polarity: the reorder really happened.
        expected = before[1:3] + before[0:1] + before[3:]
        assert after == expected, "order after drop %r, expected %r" % (after, expected)
        assert _state(page)["noNav"] is True
    finally:
        page.close()


def test_image_dropped_on_the_composer_is_attached(chromium, server, image_file):
    page = _open(chromium, server, DESKTOP)
    try:
        x, y = _center(page, "#prompt-input")
        seen = {}

        def mid():
            seen.update(_state(page))
            _shot(page, "after--desktop-file-over-composer.png")

        _file_drag(page, image_file, x, y, drop=True, before_drop=mid)
        assert seen["zoneActive"] is True, "the chat box did not light up under a file drag"
        assert seen["glow"] is True, "the chat box outline did not glow blue"
        # D1: the signal is the outline alone -- no text, no overlay.
        assert seen["hintShown"] is False
        assert seen["cover"] is False, "a page-wide drop screen is still showing"
        end = _state(page)
        assert end["images"] == 1, "the dropped image was not attached"
        assert end["zoneActive"] is False and end["hintShown"] is False
        assert end["noNav"] is True
    finally:
        page.close()


def test_file_drag_leaving_the_composer_clears_the_highlight(chromium, server, image_file):
    page = _open(chromium, server, DESKTOP)
    try:
        x, y = _center(page, "#prompt-input")
        ox, oy = _center(page, "#chat-history")
        cdp = page.context.new_cdp_session(page)
        data = {"items": [], "files": [image_file], "dragOperationsMask": 1}
        cdp.send("Input.dispatchDragEvent", {"type": "dragEnter", "x": x, "y": y, "data": data})
        cdp.send("Input.dispatchDragEvent", {"type": "dragOver", "x": x, "y": y, "data": data})
        time.sleep(0.1)
        on = _state(page)
        cdp.send("Input.dispatchDragEvent", {"type": "dragOver", "x": ox, "y": oy, "data": data})
        time.sleep(0.1)
        off = _state(page)
        cdp.send("Input.dispatchDragEvent", {"type": "dragCancel", "x": ox, "y": oy, "data": data})
        cdp.detach()
        assert on["zoneActive"] is True and on["glow"] is True
        assert off["zoneActive"] is False and off["glow"] is False
    finally:
        page.close()


@pytest.mark.parametrize("where", ["editor", "settings", "chat-history"])
def test_file_dropped_anywhere_else_is_ignored(chromium, server, image_file, where):
    page = _open(chromium, server, DESKTOP)
    try:
        if where == "settings":
            _open_roster(page, phone=False)
            x, y = _center(page, "[data-roster-card]")
        elif where == "editor":
            x, y = _center(page, ".editor-body")
        else:
            x, y = _center(page, "#chat-history")
        url = page.url
        seen = {}

        def mid():
            seen.update(_state(page))
            _shot(page, "after--desktop-file-over-%s.png" % where)

        _file_drag(page, image_file, x, y, drop=True, before_drop=mid)
        assert seen["cover"] is False, "a page-wide drop screen opened over the " + where
        assert seen["zoneActive"] is False and seen["glow"] is False
        end = _state(page)
        assert end["images"] == 0, "a file dropped on the %s was attached anyway" % where
        assert end["noNav"] is True and page.url == url, "the tab navigated to the dropped file"
    finally:
        page.close()


# ------------------------------------------------------------------ phone


def test_phone_width_composer_drop_attaches_and_elsewhere_is_ignored(chromium, server, image_file):
    page = _open(chromium, server, PHONE)
    try:
        x, y = _center(page, "#prompt-input")
        seen = {}
        _file_drag(page, image_file, x, y, drop=True, before_drop=lambda: seen.update(_state(page)))
        _shot(page, "after--phone-composer-drop.png")
        assert seen["zoneActive"] is True and seen["glow"] is True
        assert seen["hintShown"] is False and seen["cover"] is False
        assert _state(page)["images"] == 1

        ox, oy = _center(page, "#chat-history")
        other = {}
        _file_drag(page, image_file, ox, oy, drop=True, before_drop=lambda: other.update(_state(page)))
        assert other["cover"] is False and other["zoneActive"] is False
        end = _state(page)
        assert end["images"] == 1, "a file dropped outside the chat box was attached on phone"
        assert end["noNav"] is True
    finally:
        page.close()


def test_phone_width_roster_drag_shows_no_drop_screen(chromium, server):
    page = _open(chromium, server, PHONE)
    try:
        _open_roster(page, phone=True)
        _before, _after, mid, over_row = _reorder_by_mouse(
            page, "after--phone-roster-reorder-mid.png")
        assert mid["cover"] is False, "a page-wide drop screen opened during a model drag on phone"
        assert mid["zoneActive"] is False and mid["hintShown"] is False
        assert over_row is True, "something covered the model list mid-drag on phone"
    finally:
        page.close()


# rosterdrag (2026-09-26): the phone drags by the grip, like the PC.
# FIXED 2026-09-23 (stalereds root cause, D1): the loss was a Playwright
# drag-simulation artifact, not a product bug. Native HTML5 drag/drop needs a
# dragover fired on (or bubbled to) the drop target to keep accepting the
# drop; a real browser repeats dragover while the pointer rests, Playwright's
# synthetic drag does not, and a release right after a dragenter into a child
# element (the phone layout drags by the row, into ".hr-roster-mark", not the
# desktop-only grip) carried no accepted operation. 251d9759b (2026-09-22)
# added two settling mouse-moves before release in the shared
# _reorder_by_mouse test helper, which now fires that extra dragover for
# every caller. Verified here: 5/5 clean runs after that fix (2026-09-23),
# 0 assertion failures -- not a flake. roster-cards.js's own dragover/drop
# handlers (bindDrag) are unchanged by that commit.
def test_phone_width_roster_reorder_order_holds(chromium, server):
    page = _open(chromium, server, PHONE)
    try:
        _open_roster(page, phone=True)
        before, after, _mid, _over = _reorder_by_mouse(
            page, "after--phone-roster-reorder-mid.png")
        assert after == before[1:3] + before[0:1] + before[3:]
    finally:
        page.close()


# ============================================================ dropmention
#
# Where a dropped item lands, and what it becomes. The composer is read back
# as a flat string: text as typed, an inline image as [img], an @-mention chip
# as [@path]. Zero-width spaces (the caret landing spot after an image) are
# dropped and a no-break space reads as a space, so "[img] hello" means the
# picture, ONE space, then the word.

TEXT_MARKER = "drop-mention-marker-91c"
SAVED = "@.pinpals/chat-attachments/notes.txt"
# The chip shows the file's NAME, as the person asked ("paste the file name");
# it routes to the saved copy: data-file and the sent text. The hover says it
# is a copy and how to link the original instead (droppath D3).
SHOWN = "@notes.txt"
COPIED_TITLE = "Copied into this chat -- to link the original instead, paste its path"


@pytest.fixture(scope="module")
def text_file():
    folder = tempfile.mkdtemp(prefix="hr-droptxt-")
    path = os.path.join(folder, "notes.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(TEXT_MARKER + "\n")
    yield path
    try:
        os.remove(path)
        os.rmdir(folder)
    except OSError:
        pass


_COMPOSER_JS = r"""
(function () {
    function walk(node) {
        var out = '';
        node.childNodes.forEach(function (c) {
            if (c.nodeType === 3) out += c.data.replace(/​/g, '').replace(/ /g, ' ');
            else if (c.nodeName === 'IMG') out += '[img]';
            else if (c.nodeName === 'BR') out += '\n';
            else if (c.classList && c.classList.contains('at-mention')) out += '[' + c.textContent + ']';
            else out += walk(c);
        });
        return out;
    }
    return walk(document.getElementById('prompt-input'));
})()
"""


def _composer(page):
    return page.evaluate(_COMPOSER_JS)


def _set_text(page, text):
    page.evaluate("t => { window.setComposerText(t); }", text)


def _char_box(page, index):
    """The on-screen box of one character of the composer's first text node."""
    return page.evaluate(
        """i => { var n = document.getElementById('prompt-input').firstChild;
                 var r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + 1);
                 var b = r.getBoundingClientRect();
                 return {left: b.left, right: b.right, top: b.top, bottom: b.bottom}; }""",
        index,
    )


def _char_center(page, index):
    box = _char_box(page, index)
    return (box["left"] + box["right"]) / 2, (box["top"] + box["bottom"]) / 2


def _caret(page):
    return page.evaluate(
        """() => { var c = document.querySelector('.composer-drop-caret');
                  if (!c) return null;
                  var s = getComputedStyle(c), r = c.getBoundingClientRect();
                  return {shown: s.display !== 'none' && r.height > 0, left: r.left,
                          width: r.width, top: r.top, bottom: r.bottom}; }"""
    )


def _mention(page, index=0):
    return page.evaluate(
        """i => { var m = document.querySelectorAll('#prompt-input .at-mention')[i];
                 return m ? {file: m.getAttribute('data-file'), text: m.textContent,
                             title: m.getAttribute('title'),
                             editable: m.getAttribute('contenteditable'),
                             color: getComputedStyle(m).color} : null; }""",
        index,
    )


def _wait_mentions_settled(page):
    page.wait_for_function(
        "document.querySelectorAll('#prompt-input .at-mention[data-pending]').length === 0",
        timeout=10000,
    )


def test_mid_word_drop_snaps_to_the_gap_before_the_word(chromium, server, image_file):
    """D2: the pointer on the 'e' of 'hello' draws the caret before 'hello'."""
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "hello world")
        x, y = _char_center(page, 1)
        start = _char_box(page, 0)["left"]
        inside = _char_box(page, 1)["left"], _char_box(page, 2)["left"]
        seen = {}

        def mid():
            seen["caret"] = _caret(page)
            seen["state"] = _state(page)
            _shot(page, "after--desktop-caret-mid-drag.png")

        _file_drag(page, image_file, x, y, drop=True, before_drop=mid)
        caret = seen["caret"]
        assert caret and caret["shown"], "no insertion caret while dragging over the text"
        assert abs(caret["left"] - start) <= 2.5, "caret at %.1f, the gap is at %.1f" % (caret["left"], start)
        # Negative polarity: never drawn inside the word.
        assert all(abs(caret["left"] - v) > 2.5 for v in inside)
        assert seen["state"]["glow"] is True
        assert _composer(page) == "[img] hello world"
        assert _caret(page)["shown"] is False, "the caret outlived the drop"
        _shot(page, "after--desktop-image-landed-at-start.png")
    finally:
        page.close()


def test_mid_word_drop_near_the_end_of_a_word_lands_after_it(chromium, server, image_file):
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "hello world again")
        x, y = _char_center(page, 9)  # the second 'l' of "world"
        _file_drag(page, image_file, x, y, drop=True)
        assert _composer(page) == "hello world [img] again"
        _shot(page, "after--desktop-image-landed-mid-text.png")
    finally:
        page.close()


def test_drop_on_the_space_between_words_adds_single_spaces(chromium, server, image_file):
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "hello world")
        x, y = _char_center(page, 5)  # the space itself
        _file_drag(page, image_file, x, y, drop=True)
        assert _composer(page) == "hello [img] world"
    finally:
        page.close()


def test_drop_off_the_text_goes_at_the_end(chromium, server, image_file):
    """D2 fallback: no text position under the pointer -> the end."""
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "hello world")
        box = page.locator(".composer-input").bounding_box()
        # The box's own left padding: inside the chat box, outside the text.
        x, y = box["x"] + 3, box["y"] + box["height"] / 2
        assert page.evaluate(
            "(p) => !document.getElementById('prompt-input').contains(document.elementFromPoint(p[0], p[1]))",
            [x, y],
        ), "the fallback probe point is over the text"
        _file_drag(page, image_file, x, y, drop=True)
        assert _composer(page) == "hello world [img]"
    finally:
        page.close()


def test_drop_on_an_empty_box_is_just_the_item(chromium, server, image_file):
    page = _open(chromium, server, DESKTOP)
    try:
        x, y = _center(page, "#prompt-input")
        _file_drag(page, image_file, x, y, drop=True)
        assert _composer(page) == "[img]"
    finally:
        page.close()


def test_text_file_from_the_computer_becomes_a_mention_of_its_saved_copy(chromium, server, text_file):
    """D4: any other file -> an @-mention chip, routed to a copy inside the project."""
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "hello world")
        x, y = _char_center(page, 1)
        _file_drag(page, text_file, x, y, drop=True)
        _wait_mentions_settled(page)
        assert _composer(page) == "[%s] hello world" % SHOWN
        chip = _mention(page)
        assert chip["file"] == SAVED[1:] and chip["text"] == SHOWN
        assert chip["title"] == COPIED_TITLE, "hovering the mention does not say it is a copy"
        assert chip["editable"] == "false", "the mention is not one unit"
        assert chip["color"] in ("rgb(96, 165, 250)", "rgb(147, 197, 253)"), "mention is not blue: " + chip["color"]
        assert page.evaluate("window.getComposerText()").replace(" ", " ") == SAVED + " hello world"
        assert _state(page)["images"] == 0, "a text file was shown as a picture"
        saved = os.path.join(server.project_root, ".pinpals", "chat-attachments", "notes.txt")
        with open(saved, "r", encoding="utf-8") as handle:
            assert TEXT_MARKER in handle.read(), "the saved copy is not the dropped file"
        _shot(page, "after--desktop-file-mention-mid-text.png")
    finally:
        page.close()


def test_several_files_at_once_land_in_order_with_single_spaces(chromium, server, image_file, text_file):
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "see")
        x, y = _char_center(page, 2)
        cdp = page.context.new_cdp_session(page)
        data = {"items": [], "files": [image_file, text_file], "dragOperationsMask": 1}
        try:
            for kind in ("dragEnter", "dragOver", "dragOver", "drop"):
                cdp.send("Input.dispatchDragEvent", {"type": kind, "x": x, "y": y, "data": data})
                time.sleep(0.05)
        finally:
            cdp.detach()
        time.sleep(0.4)
        _wait_mentions_settled(page)
        got = _composer(page)
        # A second notes.txt in this module's project is saved as notes-2.txt.
        assert got.startswith("see [img] [@notes"), got
        assert got.endswith(".txt]") and "  " not in got, got
        sent = page.evaluate("window.getComposerText()")
        assert "@.pinpals/chat-attachments/notes" in sent, sent
    finally:
        page.close()


def test_explorer_file_dragged_onto_the_composer_becomes_a_workspace_mention(chromium, server):
    """D5: the IDE's own file list is a drag source; the mention names the workspace path."""
    page = _open(chromium, server, DESKTOP)
    try:
        page.wait_for_selector('#file-tree [data-path="%s"]' % harness.FIXTURE_FILE, timeout=20000)
        _set_text(page, "hello world")
        row = page.locator('#file-tree [data-path="%s"]' % harness.FIXTURE_FILE).first
        src = row.bounding_box()
        dx, dy = _char_center(page, 9)
        page.mouse.move(src["x"] + src["width"] / 2, src["y"] + src["height"] / 2)
        page.mouse.down()
        page.mouse.move(src["x"] + src["width"] / 2 + 6, src["y"] + 6, steps=3)
        page.mouse.move(dx, dy, steps=14)
        page.mouse.move(dx + 1, dy)
        time.sleep(0.2)
        mid = _state(page)
        caret = _caret(page)
        _shot(page, "after--desktop-explorer-drag-mid.png")
        page.mouse.up()
        time.sleep(0.4)
        assert mid["glow"] is True, "an Explorer drag did not light the chat box"
        assert caret and caret["shown"], "no caret during an Explorer drag"
        assert _composer(page) == "hello world [@%s]" % harness.FIXTURE_FILE
        assert _mention(page)["file"] == harness.FIXTURE_FILE
        assert _state(page)["zoneActive"] is False
    finally:
        page.close()


def test_undo_removes_the_dropped_item(chromium, server, image_file):
    """D6: Ctrl+Z after a drop takes the dropped item back out."""
    page = _open(chromium, server, DESKTOP)
    try:
        _set_text(page, "hello world")
        x, y = _char_center(page, 5)
        _file_drag(page, image_file, x, y, drop=True)
        assert _composer(page) == "hello [img] world"
        page.keyboard.press("Control+z")
        time.sleep(0.2)
        assert _composer(page) == "hello world", "undo left: %r" % _composer(page)
        assert _state(page)["images"] == 0
    finally:
        page.close()


def test_the_save_route_cannot_climb_out_of_the_attachments_folder(chromium, server):
    page = _open(chromium, server, DESKTOP)
    try:
        reply = page.evaluate(
            """async () => { var r = await fetch('/api/chat-attachments', {method: 'POST',
                   headers: {'Content-Type': 'application/json'},
                   body: JSON.stringify({filename: '../../x', data: btoa('climb')})});
               var body = null; try { body = await r.json(); } catch (e) {}
               return {status: r.status, body: body}; }"""
        )
        assert reply["status"] == 200, reply
        rel = reply["body"]["path"]
        folder = os.path.realpath(os.path.join(server.project_root, ".pinpals", "chat-attachments"))
        full = os.path.realpath(os.path.join(server.project_root, rel))
        assert full.startswith(folder + os.sep), rel
        above = os.path.dirname(os.path.realpath(server.project_root))
        assert not os.path.exists(os.path.join(above, "x"))
    finally:
        page.close()


def test_phone_width_file_drop_lands_where_dropped(chromium, server, image_file):
    page = _open(chromium, server, PHONE)
    try:
        _set_text(page, "hello world")
        x, y = _char_center(page, 9)
        _file_drag(page, image_file, x, y, drop=True)
        _shot(page, "after--phone-image-landed-mid-text.png")
        assert _composer(page) == "hello world [img]"
    finally:
        page.close()
