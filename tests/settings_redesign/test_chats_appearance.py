"""settingslift S7 -- Chats, Compaction, Speech, Appearance, and the two
sections split out of Appearance, in a real browser against the real server.

Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md (S7 row, C3, C4,
C15 and "## Revision 2"). Plan (the LA's section-by-section read is binding):
docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md.

What this file proves, each against the page a person sees:

- "Chats" (was "Chat & history") has one line saying what it is and keeps
  only: where chats are saved, download (export) and import, cleaning up old
  chat files (asked in the Settings dialog), auto-delete after N days (off by
  default) and automatic titles. Memories and learning moved to Agent identity.
- Appearance holds theme, accent colour, text size, density and code font;
  none works yet, so each is Coming soon with a switched-off control.
- The sound setting lives in "Sound & notifications"; the shortcut map is its
  own searchable "Keyboard shortcuts" section.
- Sliders print their values, and the printed value follows the slider.
- Every group in these sections has exactly one title.
- The compaction rows stay Coming soon until compaction runs.
- Every setting that saved before still saves to the same place.

Every click and key is real input (Playwright mouse / keyboard / touchscreen,
which are CDP Input events). Page scripts only READ state, except the one
cleanup scan answer the dialog test stands in for (named there).
"""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, TESTS)

import lib_phone_shell_harness as harness  # noqa: E402

playwright_api = pytest.importorskip("playwright.sync_api")

DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
S7_SECTIONS = ["chat-history", "compaction", "speech", "appearance", "sound", "shortcuts"]
CHATS_ROWS = ["chat-history.location", "chat-history.export", "chat-history.import",
              "chat-history.storage-cleanup", "chat-history.auto-delete", "chat-history.auto-titles"]
CHATS_SOON = ["chat-history.import", "chat-history.auto-delete", "chat-history.auto-titles"]
APPEARANCE_ROWS = ["appearance.theme", "appearance.accent", "appearance.text-size",
                   "appearance.density", "appearance.code-font"]
COMPACTION_IDS = ["compaction.auto", "compaction.trigger-percent", "compaction.trigger-token-cap",
                  "compaction.model", "compaction.focus", "compaction.keep-last-n",
                  "compaction.summary-card", "compaction.summary-length",
                  "compaction.context-usage", "compaction.history"]
# Where every setting these sections held before S7 saved (settings-registry.js
# at master 4bea2a4f9). S7 moves rows; it never moves where a value is kept.
SAVED_BEFORE = {
    "chat-history.memories": ["customizations", "memories"],
    "chat-history.learning": ["customizations", "learning"],
    "compaction.auto": ["config", "compaction.auto_enabled"],
    "compaction.trigger-percent": ["config", "compaction.trigger_percent"],
    "compaction.trigger-token-cap": ["config", "compaction.trigger_token_cap"],
    "compaction.model": ["config", "compaction.model"],
    "compaction.focus": ["config", "compaction.focus_instructions"],
    "compaction.keep-last-n": ["config", "compaction.keep_last_n"],
    "compaction.summary-card": ["config", "compaction.summary_card"],
    "compaction.summary-length": ["config", "compaction.summary_length"],
    "compaction.context-usage": ["config", "compaction.context_usage"],
    "compaction.history": ["config", "compaction.history"],
    "chat-history.summarizer-enabled": ["config", "summarizer.enabled"],
    "chat-history.summarizer": ["config", "summarizer"],
    "speech.voice": ["readaloud", "voiceURI"],
    "speech.speed": ["readaloud", "rate"],
    "speech.pitch": ["readaloud", "pitch"],
    "speech.volume": ["readaloud", "volume"],
    "speech.read-thinking": ["readaloud", "includeThinking"],
    "speech.read-tools": ["readaloud", "includeTools"],
    "appearance.audio-notifications": ["local", "audioNotificationsEnabled"],
}


# ------------------------------------------------------------------ fixtures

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
def pw():
    with playwright_api.sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            yield browser
        finally:
            browser.close()


class Page:
    """One browser page with its page errors collected."""

    def __init__(self, browser, phone=False, downloads=False):
        opts = {"viewport": PHONE if phone else DESKTOP, "accept_downloads": downloads}
        if phone:
            opts.update({"is_mobile": True, "has_touch": True, "device_scale_factor": 2})
        self.ctx = browser.new_context(**opts)
        self.page = self.ctx.new_page()
        self.errors = []
        self.native = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("dialog", lambda d: (self.native.append(d.message), d.dismiss()))
        self.phone = phone

    def close(self):
        self.ctx.close()


@pytest.fixture()
def desk(pw):
    p = Page(pw, downloads=True)
    yield p
    p.close()


@pytest.fixture()
def phone(pw):
    p = Page(pw, phone=True)
    yield p
    p.close()


# ------------------------------------------------------------------ helpers

def row(sid):
    return ("(function(){var a=document.querySelectorAll('[data-setting-id=%s]');"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return a[0]||null;})()"
            % json.dumps(sid))


def section_js(sid):
    return ("(function(){var a=document.querySelectorAll('[data-settings-section=%s]');"
            "for(var i=0;i<a.length;i++){if(a[i].tagName!=='BUTTON'&&a[i].getClientRects().length)return a[i];}"
            "return null;})()" % json.dumps(sid))


def open_desktop(p, server, section):
    page = p.page
    page.goto(server.url)
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined",
                           timeout=45000)
    page.evaluate("window.settingsModal.open({section: %s})" % json.dumps(section))
    page.wait_for_function(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=%s][aria-selected=\"true\"]') !== null"
        % json.dumps(section), timeout=20000)
    page.wait_for_function("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20000)


def open_phone(p, server, section):
    page = p.page
    page.goto(server.url)
    page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                           timeout=45000)
    page.wait_for_function("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45000)
    press(p, "document.getElementById('hr-bar-settings')")
    page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=10000)
    press(p, "document.querySelector('#hr-sheet-body button[data-settings-section=%s]')" % json.dumps(section))
    page.wait_for_function("document.querySelector('[data-phone-level=\"b\"]') !== null", timeout=10000)
    # The phone sheet loads saved values when a row that holds one is drawn;
    # a section with none (Keyboard shortcuts) has nothing to load.
    page.wait_for_function("window.SettingsSave && (window.SettingsSave.isPrimed() || !document.querySelector("
                           "'[data-phone-level=\"b\"] [data-setting-kind=\"row\"]'))", timeout=20000)


def press(p, js):
    """A real click (desktop) or tap (phone) at the centre of the node `js`."""
    page = p.page
    box = page.evaluate("(function(){var n=%s; if(!n) return null; n.scrollIntoView({block:'center'});"
                        "var r=n.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2,"
                        " w:r.width, h:r.height};})()" % js)
    assert box and box["w"] > 0 and box["h"] > 0, "nothing on screen to press: %s" % js
    if p.phone:
        page.touchscreen.tap(box["x"], box["y"])
    else:
        page.mouse.click(box["x"], box["y"])


def text_of(p, js):
    return p.page.evaluate("(function(){var n=%s; return n ? n.innerText : null;})()" % js)


def rows_in(p, section):
    return p.page.evaluate("[].map.call(%s.querySelectorAll('[data-setting-id]'), function(r){"
                           "return r.getAttribute('data-setting-id');})" % section_js(section))


def parked_state(p, sid):
    return p.page.evaluate("""(function(){var r=%s; if(!r) return null;
      var pill=r.querySelector('[data-setting-status] .hr-set-pill[data-tone="later"]');
      var ctl=[].slice.call(r.querySelectorAll('.hr-setting-control button, .hr-setting-control select,'
        + ' .hr-setting-control input'));
      return {pill: pill ? pill.textContent.trim() : null,
              live: ctl.filter(function(c){return !c.disabled;}).length,
              controls: ctl.length, parked: r.getAttribute('data-parked')};})()""" % row(sid))


def registry(p, expr):
    return p.page.evaluate("(function(reg){return %s;})(window.SettingsRegistry)" % expr)


def no_page_errors(p):
    assert p.errors == [], "page errors: %s" % p.errors
    assert p.native == [], "a browser dialog was raised: %s" % p.native


# ================================================================== Chats

def test_chats_is_named_says_what_it_is_and_keeps_only_its_six_rows(desk, server):
    open_desktop(desk, server, "chat-history")
    tab = text_of(desk, "document.querySelector('#settings-modal [data-section-id=\"chat-history\"]')")
    assert tab and tab.strip() == "Chats", "the nav still reads %r" % tab
    title = text_of(desk, section_js("chat-history") + ".querySelector('.hr-settings-section-title')")
    assert title.strip() == "Chats"
    intro = text_of(desk, section_js("chat-history") + ".querySelector('[data-section-intro]')").strip()
    assert intro.count(". ") == 0 and intro.endswith("."), "not one line: %r" % intro
    assert "chat" in intro.lower()
    got = rows_in(desk, "chat-history")
    assert sorted(got) == sorted(CHATS_ROWS), "Chats rows: %s" % got
    no_page_errors(desk)


def test_memories_and_learning_moved_to_agent_identity_and_still_save_there(desk, server):
    open_desktop(desk, server, "agent-identity")
    got = rows_in(desk, "agent-identity")
    for sid in ("chat-history.memories", "chat-history.learning"):
        assert sid in got, "%s is not under Agent identity: %s" % (sid, got)
    moved = registry(desk, "['chat-history.memories','chat-history.learning'].map(function(i){"
                           "var d=reg.getSetting(i); return [d.section, d.save.store, d.save.path];})")
    assert moved == [["agent-identity", "customizations", "memories"],
                     ["agent-identity", "customizations", "learning"]]
    no_page_errors(desk)


def test_where_chats_are_saved_shows_the_folder_and_the_count(desk, server):
    open_desktop(desk, server, "chat-history")
    page = desk.page
    page.wait_for_function("(function(){var r=%s; return r && r.querySelector('[data-chats-folder]')"
                           " && r.querySelector('[data-chats-folder]').textContent.length > 0;})()"
                           % row("chat-history.location"), timeout=15000)
    folder = text_of(desk, row("chat-history.location") + ".querySelector('[data-chats-folder]')")
    count = text_of(desk, row("chat-history.location") + ".querySelector('[data-chats-count]')")
    served = page.evaluate("fetch('/api/chats/location').then(function(r){return r.json();})")
    files = page.evaluate("fetch('/api/chats').then(function(r){return r.json();})")["files"]
    assert folder.strip() == served["folder"], (folder, served)
    assert folder.strip().endswith("chats"), folder
    assert ":" not in folder and not folder.startswith("/"), "the shown folder is absolute: %r" % folder
    n = len(files)
    assert count.strip() == ("1 chat" if n == 1 else "%d chats" % n) + " in this project", count
    assert served["count"] == n
    assert os.path.isdir(served["path"]), "the copied path is not a folder: %s" % served["path"]
    no_page_errors(desk)


def test_the_folder_shown_never_names_the_machine():
    """The readout shows the folder from the HyperRelay folder; a chats folder
    elsewhere (another drive, or outside) shows only its last three parts."""
    sys.path.insert(0, REPO)
    from server.routes.chat_location import display_folder
    base = os.path.join("C:" + os.sep, "Users", "someone", "HyperRelay", "relay")
    inside = os.path.join(base, "workspaces", "p1", "chats")
    assert display_folder(inside, base) == "relay/workspaces/p1/chats"
    other_drive = os.path.join("D:" + os.sep, "backup", "a", "b", "chats")
    assert display_folder(other_drive, base) == "a/b/chats"
    outside = os.path.join("C:" + os.sep, "Users", "someone", "elsewhere", "x", "chats")
    assert display_folder(outside, base) == "elsewhere/x/chats"


def test_the_folder_error_says_only_that_it_failed_and_logs_the_detail(monkeypatch, caplog):
    """Review N3: a failed read never puts the exception text (which may hold
    a full path) in the answer; the detail goes to the server log only."""
    sys.path.insert(0, REPO)
    from server.routes import chat_location
    secret = os.path.join("C:" + os.sep, "Users", "someone", "HyperRelay", "relay", "chats")

    def boom(*_a, **_k):
        raise OSError("access denied: %s" % secret)

    sent = []
    monkeypatch.setattr(chat_location, "display_folder", boom)
    monkeypatch.setattr(chat_location, "send_json_error", lambda h, m, status=500: sent.append(m))
    monkeypatch.setattr(chat_location, "send_json_response", lambda h, d, status=200: sent.append(d))
    with caplog.at_level("WARNING", logger=chat_location.__name__):
        assert chat_location.handle_get_location(object()) is True
    assert sent == ["Could not read the chats folder."], sent
    assert secret not in repr(sent) and "someone" not in repr(sent), sent
    assert any(secret in r.getMessage() for r in caplog.records), "the detail is not logged"


# Review B1, B2, N1, N2 (2026-09-24): the words must be true. Each pair is
# (text the page must show, text it must no longer show).
WORDING = [
    ("section", "chat-history", "Where your chats are kept on this PC, and how to download or tidy them.",
     "bring back"),
    ("group", "your-chats", "Your chats are saved as files on this PC as you go.",
     "Nothing is sent anywhere"),
]


def test_the_words_say_only_what_is_true(desk, server):
    open_desktop(desk, server, "chat-history")
    for kind, gid, want, gone in WORDING:
        field = "sentence" if kind == "section" else "blurb"
        got = registry(desk, "reg.%s.filter(function(x){return x.id===%s;})[0].%s"
                       % ("SECTIONS" if kind == "section" else "GROUPS", json.dumps(gid), field))
        assert got == want, (gid, got)
        assert gone.lower() not in got.lower(), (gid, got)
    page_text = text_of(desk, section_js("chat-history"))
    assert WORDING[0][2] in page_text and WORDING[1][2] in page_text, page_text[:400]
    assert "bring back" not in page_text.lower() and "nothing is sent" not in page_text.lower()
    # Compaction never runs yet: the sentence says what it WILL do, and that it is coming soon.
    open_desktop(desk, server, "compaction")
    sentence = registry(desk, "reg.SECTIONS.filter(function(x){return x.id==='compaction';})[0].sentence")
    assert "coming soon" in sentence.lower(), sentence
    assert " will " in sentence, sentence
    assert "are summarised" not in sentence and "Keep long chats" not in sentence, sentence
    intro = text_of(desk, section_js("compaction") + ".querySelector('.hr-settings-section-blurb')")
    assert intro.strip() == sentence, (intro, sentence)
    no_page_errors(desk)


def test_no_settings_module_is_over_the_size_limit():
    """Review N4: the registry was 748 lines; every settings JS file stays under 700."""
    folder = os.path.join(REPO, "js", "components", "settings")
    over = {}
    for name in sorted(os.listdir(folder)):
        if name.endswith(".js"):
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                n = sum(1 for _ in fh)
            if n >= 700:
                over[name] = n
    assert not over, over


def test_download_all_chats_saves_one_file_holding_every_chat(desk, server):
    page = desk.page
    open_desktop(desk, server, "chat-history")
    served = page.evaluate("fetch('/api/chats/location').then(function(r){return r.json();})")
    marker = "s7 export test message"
    with open(os.path.join(served["path"], "s7-export-check.json"), "w", encoding="utf-8") as handle:
        json.dump([{"id": "s7-m1", "role": "user", "content": marker}], handle)
    files = page.evaluate("fetch('/api/chats').then(function(r){return r.json();})")["files"]
    button = row("chat-history.export") + ".querySelector('.hr-setting-control button')"
    assert text_of(desk, button).strip() == "Download"
    with page.expect_download(timeout=20000) as info:
        press(desk, button)
    download = info.value
    assert download.suggested_filename.startswith("hyperrelay-chats-")
    assert download.suggested_filename.endswith(".json")
    with open(download.path(), "r", encoding="utf-8") as handle:
        blob = json.load(handle)
    assert blob["format"] == "hyperrelay-chats" and blob["version"] == 1
    assert sorted(c["file"] for c in blob["chats"]) == sorted(files)
    mine = [c for c in blob["chats"] if c["file"] == "s7-export-check.json"][0]
    assert mine["messages"][0]["content"] == marker
    page.wait_for_function("(function(){var n=%s.querySelector('[data-action-result]');"
                           " return n && !n.hidden && n.textContent.length > 0;})()"
                           % row("chat-history.export"), timeout=10000)
    said = text_of(desk, row("chat-history.export") + ".querySelector('[data-action-result]')")
    n = len(files)
    want = "Downloaded %s as %s." % ("1 chat" if n == 1 else "%d chats" % n, download.suggested_filename)
    assert said.strip() == want, said
    no_page_errors(desk)


def test_clean_up_with_nothing_to_remove_says_so_and_asks_nothing(desk, server):
    page = desk.page
    open_desktop(desk, server, "chat-history")
    button = row("chat-history.storage-cleanup") + ".querySelector('.hr-setting-control button')"
    assert text_of(desk, button).strip() == "Clean up"
    press(desk, button)
    page.wait_for_function("(function(){var n=%s.querySelector('[data-action-result]');"
                           " return n && !n.hidden && n.textContent.length > 0;})()"
                           % row("chat-history.storage-cleanup"), timeout=20000)
    said = text_of(desk, row("chat-history.storage-cleanup") + ".querySelector('[data-action-result]')")
    assert said.strip() == "Nothing to clean up. Your chat files are tidy.", said
    assert page.evaluate("document.querySelector('#modal-root [data-set-dialog]')") is None
    no_page_errors(desk)


# The one stand-in in this file: the scan's answer, so there is something to
# clean in a fresh test project. The delete request itself goes to the real
# server, which re-derives what to delete (it never trusts the page).
FAKE_SCAN = """(function(){
  if (!window.__s7Real) window.__s7Real = window.fetch.bind(window);
  window.__s7Posts = [];
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var m = String((init && init.method) || 'GET').toUpperCase();
    if (m === 'GET' && u.indexOf('/api/cleanup/scan') !== -1) {
      return Promise.resolve(new Response(JSON.stringify({
        chats: {total: 2, message_count: 4},
        checkpoints: {total: 5, orphaned: 3, orphaned_ids: [], storage_bytes: 20480},
        workspaces: {total: 1, storage_bytes: 0},
        sidecars: {count: 2, storage_bytes: 4096}, total_orphaned_bytes: 0}),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    if (m === 'POST' && u.indexOf('/api/cleanup/execute') !== -1) window.__s7Posts.push(init.body);
    return window.__s7Real(input, init);
  };
  return 1;
})()"""

DLG = "document.querySelector('#modal-root [data-set-dialog]')"


def test_clean_up_asks_in_the_settings_dialog_and_keep_them_sends_nothing(desk, server):
    page = desk.page
    open_desktop(desk, server, "chat-history")
    page.evaluate(FAKE_SCAN)
    button = row("chat-history.storage-cleanup") + ".querySelector('.hr-setting-control button')"
    press(desk, button)
    page.wait_for_function("%s !== null" % DLG, timeout=15000)
    dialog = text_of(desk, DLG)
    assert "Clean up old chat files?" in dialog, dialog
    assert "3 leftover checkpoints" in dialog and "2 old undo copies" in dialog, dialog
    assert "cannot be brought back" in dialog, dialog
    focused = page.evaluate("document.activeElement && document.activeElement.hasAttribute('data-dialog-cancel')")
    assert focused, "a danger dialog must focus Cancel first"
    press(desk, DLG + ".querySelector('[data-dialog-cancel]')")
    page.wait_for_function("%s === null" % DLG, timeout=10000)
    assert page.evaluate("window.__s7Posts.length") == 0, "Keep them still sent a delete"
    no_page_errors(desk)


def test_clean_up_confirmed_deletes_through_the_real_server_and_says_what_went(desk, server):
    page = desk.page
    open_desktop(desk, server, "chat-history")
    page.evaluate(FAKE_SCAN)
    press(desk, row("chat-history.storage-cleanup") + ".querySelector('.hr-setting-control button')")
    page.wait_for_function("%s !== null" % DLG, timeout=15000)
    press(desk, DLG + ".querySelector('[data-dialog-confirm]')")
    page.wait_for_function("%s === null" % DLG, timeout=20000)
    posts = page.evaluate("window.__s7Posts")
    assert [json.loads(b) for b in posts] == [{"checkpoints": True, "sidecars": True}], posts
    page.wait_for_function("(function(){var n=%s.querySelector('[data-action-result]');"
                           " return n && !n.hidden && /^Cleaned up/.test(n.textContent);})()"
                           % row("chat-history.storage-cleanup"), timeout=10000)
    said = text_of(desk, row("chat-history.storage-cleanup") + ".querySelector('[data-action-result]')")
    # the real server re-derived the list and found nothing in a fresh project
    assert said.strip() == "Cleaned up: 0 leftover checkpoints and 0 old undo copies removed.", said
    no_page_errors(desk)


def test_chats_rows_that_do_not_work_yet_are_coming_soon_never_dead(desk, server):
    open_desktop(desk, server, "chat-history")
    for sid in CHATS_SOON:
        s = parked_state(desk, sid)
        assert s and s["pill"] == "Coming soon", (sid, s)
        assert s["controls"] >= 1 and s["live"] == 0, "%s offers a live control: %s" % (sid, s)
    auto = registry(desk, "reg.getSetting('chat-history.auto-delete').defaultValue")
    assert auto == "never", "auto-delete must be off by default, got %r" % auto
    shown = desk.page.evaluate("%s.querySelector('select').value" % row("chat-history.auto-delete"))
    assert shown == "never"
    no_page_errors(desk)


# ================================================================== Appearance, Sound, Shortcuts

def test_appearance_holds_real_appearance_each_coming_soon(desk, server):
    open_desktop(desk, server, "appearance")
    got = rows_in(desk, "appearance")
    assert sorted(got) == sorted(APPEARANCE_ROWS), got
    for sid in APPEARANCE_ROWS:
        s = parked_state(desk, sid)
        assert s and s["pill"] == "Coming soon", (sid, s)
        assert s["controls"] >= 1 and s["live"] == 0, (sid, s)
    theme = desk.page.evaluate("[].map.call(%s.querySelectorAll('option'), function(o){return o.textContent;})"
                               % row("appearance.theme"))
    assert theme == ["Dark", "Light", "Match the computer"], theme
    assert "Match my computer" not in theme, theme
    # nothing stored means the default is in force: the box shows it, not option one
    shown = desk.page.evaluate("JSON.stringify(%s.map(function(i){var a=document.querySelectorAll("
                               "'[data-setting-id=\"'+i+'\"] select'); return a.length ? a[0].value : null;}))"
                               % json.dumps(APPEARANCE_ROWS))
    defaults = registry(desk, "%s.map(function(i){return reg.getSetting(i).defaultValue;})"
                        % json.dumps(APPEARANCE_ROWS))
    assert json.loads(shown) == defaults, (shown, defaults)
    no_page_errors(desk)


def test_sound_lives_in_sound_and_notifications_and_a_click_saves_it(desk, server):
    page = desk.page
    open_desktop(desk, server, "sound")
    tab = text_of(desk, "document.querySelector('#settings-modal [data-section-id=\"sound\"]')").strip()
    assert tab == "Sound & notifications", tab
    assert rows_in(desk, "sound") == ["appearance.audio-notifications"]
    before = page.evaluate("localStorage.getItem('audioNotificationsEnabled')")
    press(desk, row("appearance.audio-notifications") + ".querySelector('[role=switch]')")
    page.wait_for_function("%s.getAttribute('data-save-state') === 'saved'" % row("appearance.audio-notifications"),
                           timeout=10000)
    after = page.evaluate("localStorage.getItem('audioNotificationsEnabled')")
    assert after in ("true", "false") and after != (before or "true"), (before, after)
    where = text_of(desk, row("appearance.audio-notifications") + ".querySelector('[data-saved-where]')")
    assert where and where.strip() == "Saved on this device", where
    no_page_errors(desk)


def shortcut_names(p):
    return p.page.evaluate("[].filter.call(document.querySelectorAll('[data-shortcut]'), function(n){"
                           "return n.getClientRects().length;}).map(function(n){"
                           "return n.querySelector('[data-shortcut-name]').textContent;})")


def test_keyboard_shortcuts_is_its_own_section_listing_every_shortcut(desk, server):
    page = desk.page
    open_desktop(desk, server, "shortcuts")
    tab = text_of(desk, "document.querySelector('#settings-modal [data-section-id=\"shortcuts\"]')").strip()
    assert tab == "Keyboard shortcuts", tab
    want = page.evaluate("window.ShortcutManager.getAll().filter(function(d){return !d.hidden;})"
                         ".map(function(d){return d.description;})")
    got = shortcut_names(desk)
    assert len(want) >= 10 and sorted(got) == sorted(want), (got, want)
    keys = text_of(desk, "document.querySelector('[data-shortcut=\"new-chat\"] [data-shortcut-keys]')")
    assert keys and "Ctrl" in keys and "L" in keys, keys
    no_page_errors(desk)


def test_keyboard_shortcuts_search_finds_by_words_and_by_keys(desk, server):
    page = desk.page
    open_desktop(desk, server, "shortcuts")
    box = "document.querySelector('[data-shortcut-search]')"
    press(desk, box)
    page.keyboard.type("send")
    page.wait_for_timeout(250)
    assert shortcut_names(desk) == ["Send message"], shortcut_names(desk)
    page.keyboard.press("Control+A")
    page.keyboard.type("ctrl+l")
    page.wait_for_timeout(250)
    assert shortcut_names(desk) == ["Start a new chat"], shortcut_names(desk)
    page.keyboard.press("Control+A")
    page.keyboard.type("zzqq")
    page.wait_for_timeout(250)
    assert shortcut_names(desk) == []
    empty = text_of(desk, "document.querySelector('[data-shortcut-empty]')")
    assert empty and "No shortcut matches" in empty, empty
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)
    assert page.evaluate("%s.value" % box) == ""
    assert len(shortcut_names(desk)) >= 10, "Esc did not clear the shortcut search"
    assert page.evaluate("!document.getElementById('settings-modal').classList.contains('hidden')"), \
        "Esc in the shortcut search closed Settings instead of clearing"
    no_page_errors(desk)


def test_settings_search_reaches_the_new_sections(desk, server):
    page = desk.page
    hits = None
    open_desktop(desk, server, "model-providers")
    for word, sid in (("shortcut", "appearance.keyboard-shortcuts"), ("chime", "appearance.audio-notifications"),
                      ("theme", "appearance.theme"), ("export", "chat-history.export")):
        hits = page.evaluate("window.SettingsSearch ? window.SettingsSearch.filterSettings(%s).map("
                             "function(h){return h.id;}) : null" % json.dumps(word))
        assert hits is not None and sid in hits, (word, hits)
    no_page_errors(desk)


# ================================================================== Speech, Compaction

def printed(p, sid):
    return text_of(p, row(sid) + ".querySelector('[data-slider-value]')")


def test_sliders_print_their_values_and_follow_the_slider(desk, server):
    page = desk.page
    open_desktop(desk, server, "speech")
    assert printed(desk, "speech.speed").strip() == "1.0x"
    assert printed(desk, "speech.pitch").strip() == "1.0"
    assert printed(desk, "speech.volume").strip() == "100%"
    press(desk, row("speech.speed") + ".querySelector('input[type=range]')")
    page.keyboard.press("Home")
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(200)
    value = page.evaluate("%s.querySelector('input[type=range]').value" % row("speech.speed"))
    assert printed(desk, "speech.speed").strip() == "%.1fx" % float(value), (printed(desk, "speech.speed"), value)
    page.wait_for_function("%s.getAttribute('data-save-state') === 'saved'" % row("speech.speed"), timeout=10000)
    saved = page.evaluate("JSON.parse(localStorage.getItem('hr.readAloud.settings') || '{}').rate")
    assert abs(float(saved) - float(value)) < 1e-9, (saved, value)
    label = page.evaluate("%s.querySelector('input[type=range]').getAttribute('aria-valuetext')"
                          % row("speech.speed"))
    assert label == "%.1fx" % float(value), label
    press(desk, row("speech.speed") + ".querySelector('[data-row-reset]')")
    page.wait_for_function("%s.querySelector('[data-slider-value]').textContent === '1.0x'" % row("speech.speed"),
                           timeout=10000)
    no_page_errors(desk)


def test_speech_rows_say_they_are_saved_on_this_device(desk, server):
    open_desktop(desk, server, "speech")
    for sid in ("speech.voice", "speech.speed", "speech.pitch", "speech.volume",
                "speech.read-thinking", "speech.read-tools"):
        where = text_of(desk, row(sid) + ".querySelector('[data-saved-where]')")
        assert where and where.strip() == "Saved on this device", (sid, where)
    for sid in ("speech.preview", "speech.copy-log"):
        assert desk.page.evaluate("%s.querySelector('[data-saved-where]')" % row(sid)) is None, sid
    no_page_errors(desk)


def test_compaction_rows_stay_coming_soon_with_the_rest_folded(desk, server):
    page = desk.page
    open_desktop(desk, server, "compaction")
    for sid in COMPACTION_IDS:
        s = parked_state(desk, sid)
        assert s and s["pill"] == "Coming soon", (sid, s)
        assert s["live"] == 0, (sid, s)
    notice = text_of(desk, section_js("compaction") + ".querySelector('[data-group-notice]')")
    assert notice and "nothing here changes anything yet" in notice, notice
    folded = page.evaluate("[].map.call(%s.querySelectorAll('[data-more-body] [data-setting-id]'),"
                           " function(r){return r.getAttribute('data-setting-id');})" % section_js("compaction"))
    assert len(folded) == 7 and "compaction.auto" not in folded, folded
    no_page_errors(desk)


# ================================================================== every S7 section

TITLES = """(function(sec){
  return [].map.call(sec.querySelectorAll('[data-settings-group]'), function(g){
    var all = [].slice.call(g.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading],.hr-settings-group-title'));
    var t = all.filter(function(n){ return !all.some(function(o){ return o !== n && o.contains(n); }); });
    return {group: g.getAttribute('data-settings-group'), titles: t.map(function(n){return n.textContent.trim();})};
  });
})(%s)"""


@pytest.mark.parametrize("section", S7_SECTIONS)
def test_one_title_per_group(desk, server, section):
    open_desktop(desk, server, section)
    groups = desk.page.evaluate(TITLES % section_js(section))
    assert groups, "no groups drawn in %s" % section
    for g in groups:
        assert len(g["titles"]) == 1, "%s / %s has titles %s" % (section, g["group"], g["titles"])
    no_page_errors(desk)


@pytest.mark.parametrize("section", S7_SECTIONS)
def test_phone_draws_the_same_rows_without_sideways_scroll(phone, desk, server, section):
    open_desktop(desk, server, section)
    want = rows_in(desk, section)
    open_phone(phone, server, section)
    got = phone.page.evaluate("[].map.call(document.querySelectorAll('[data-phone-level=\"b\"] [data-setting-id]'),"
                              " function(r){return r.getAttribute('data-setting-id');})")
    assert sorted(got) == sorted(want), (got, want)
    wide = phone.page.evaluate("document.documentElement.scrollWidth")
    assert wide <= PHONE["width"], "sideways scroll on the phone: %d" % wide
    no_page_errors(phone)


def test_every_setting_still_saves_where_it_did(desk, server):
    open_desktop(desk, server, "chat-history")
    now = registry(desk, "(function(){var o={}; %s.forEach(function(i){var d=reg.getSetting(i);"
                         " o[i]=d?[d.save.store,d.save.path]:null;}); return o;})()" % json.dumps(list(SAVED_BEFORE)))
    assert now == SAVED_BEFORE
