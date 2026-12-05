/*
 * phone-shell.js -- the IDE notices it is on a phone and lays itself out for
 * a thumb.
 *
 * Plan: docs/PLANS/ide-phone/
 *       2026-09-18-phonelayout-slice1-the-chat-first-bottom-bar-and-sheets.md
 * (shell origin: docs/PLANS/done/away-from-home/2026-09-15-phonelayout-the-ide-knows-it-is-on-a-phone-and-lays-itself-out-for-a-thumb.md)
 *
 * WHAT THIS IS. Chat is the home screen. A four-item bottom bar -- Files,
 * Loop, Settings, Model -- opens a sheet that slides up over the chat.
 * Viewer stays a full-screen pane, opened from a file tap, with a back
 * control in the editor tab bar. Same DOM as the desktop; CSS re-homes it.
 * Sheet bodies for Loop / Settings / Model are empty titled hosts this slice.
 *
 * WHAT THIS IS NOT. It is not a layout engine. Every measurement in pixels
 * lives in phone-shell.css; this file writes two attributes and one custom
 * property, and the stylesheet does the rest. If a rule here starts computing
 * a height, it is in the wrong file.
 *
 * DETECTION IS THE VIEWPORT, NEVER THE DEVICE (plan decision 1). No user
 * agent is read anywhere in this file. The media query below is the same one
 * phone-shell.css is scoped to, evaluated by the browser and not re-derived,
 * so the CSS and the JS cannot drift apart about which layout is on screen.
 */

(function () {
    'use strict';

    /* The one place the rule is written. phone-shell.css repeats the SCOPE
     * (`[data-shell="phone"]`) but not the QUERY -- the attribute this sets is
     * what the stylesheet keys off, so there is exactly one evaluation. */
    var PHONE_QUERY = '(max-width: 600px), (pointer: coarse) and (max-width: 900px)';
    var SHEET_CLOSE_PX = 80;
    var SHEET_TITLES = {
        files: 'Files',
        dashboard: 'Loop',
        settings: 'Settings',
        model: 'Model',
        mode: 'Mode'
    };

    /* A stream that has said nothing for this long, across a trip to the
     * background, is treated as dropped rather than as quiet. */
    var STALE_STREAM_MS = 45000;

    var mql = null;
    var listeners = [];
    var lastStreamEventAt = 0;
    var noticeTimer = null;
    var nativeOpenFileInEditor = null;
    var userHasActed = false;
    var askedForAFile = false;          /* a file was opened on request, not restored */
    var openTicket = 0;                 /* bumped by every open; see openFileOnPhone */
    var closedAt = -1;                  /* the ticket current when the file was last closed */
    var landing = 0;                    /* opens handed to the editor and not yet finished */
    var state = { shell: 'desktop', tab: 'chat', sheet: '', openFile: '' };

    /* ------------------------------------------------------------------ dom */

    function el(tag, props, kids) {
        var node = document.createElement(tag);
        Object.keys(props || {}).forEach(function (key) {
            if (key === 'class') { node.className = props[key]; return; }
            if (key === 'text') { node.textContent = props[key]; return; }
            node.setAttribute(key, props[key]);
        });
        (kids || []).forEach(function (kid) { if (kid) { node.appendChild(kid); } });
        return node;
    }

    function barButton(id, tab, icon, label) {
        var button = el('button', {
            id: id,
            type: 'button',
            class: 'hr-bar-btn',
            role: 'tab',
            'aria-selected': 'false',
            'data-phone-tab': tab
        }, [
            el('i', { class: icon, 'aria-hidden': 'true' }),
            el('span', { class: 'hr-bar-label', text: label })
        ]);
        button.addEventListener('click', function () {
            if (state.sheet === tab) { dismissSheet(); }
            else { openSheet(tab); }
        });
        return button;
    }

    function buildChrome() {
        if (document.getElementById('hr-phone-bar')) { return; }

        document.body.appendChild(el('div', {
            id: 'hr-phone-scrim',
            'aria-hidden': 'true'
        }));
        document.getElementById('hr-phone-scrim')
            .addEventListener('click', function () { dismissSheet(); });

        document.body.appendChild(el('div', {
            id: 'hr-phone-sheet',
            role: 'dialog',
            'aria-modal': 'true',
            'aria-labelledby': 'hr-sheet-title',
            'aria-hidden': 'true'
        }, [
            el('h2', { id: 'hr-sheet-title', text: '' }),
            el('div', { id: 'hr-sheet-body' }),
            el('div', { id: 'hr-sheet-footer' })
        ]));

        var bar = el('nav', {
            id: 'hr-phone-bar',
            role: 'tablist',
            'aria-label': 'Sections'
        }, [
            barButton('hr-bar-files', 'files', 'ri-folder-3-line', 'Files'),
            barButton('hr-bar-dashboard', 'dashboard', 'ri-dashboard-line', 'Loop'),
            barButton('hr-bar-settings', 'settings', 'ri-settings-3-line', 'Settings'),
            barButton('hr-bar-model', 'model', 'ri-cpu-line', 'Model')
        ]);
        document.body.appendChild(bar);

        document.body.appendChild(el('div', {
            id: 'hr-phone-notice',
            role: 'status',
            'aria-live': 'polite'
        }));

        /* The back arrow lives inside the editor's own tab bar rather than
         * floating over it, so it scrolls and hides with the pane it belongs
         * to. editor-pane.js does not know it is there. */
        var tabbar = document.querySelector('.editor-pane .editor-tabbar');
        if (tabbar && !document.getElementById('hr-phone-back')) {
            var back = el('button', {
                id: 'hr-phone-back',
                type: 'button',
                'aria-label': 'Back to chat'
            }, [el('i', { class: 'ri-arrow-left-line', 'aria-hidden': 'true' })]);
            back.addEventListener('click', function () { show('chat'); });
            tabbar.appendChild(back);
        }

        /* The large-file question, folding and the tab's X are
         * phone-editor.js (census rows 7, 8, 10). */
        if (window.PhoneEditor) {
            window.PhoneEditor.install({
                editorBody: document.querySelector('.editor-pane .editor-body'),
                notice: function (text) { notice(text, 6000); }
            });
        }
        if (window.PhoneTools && typeof window.PhoneTools.mount === 'function') {
            window.PhoneTools.mount();
        }

        /* Everything that gets somebody OUT of a sheet -- the drag, the
         * button, Escape, the one-time hint -- is phone-sheet-controls.js. */
        if (window.PhoneSheetControls) {
            window.PhoneSheetControls.install({
                sheet: document.getElementById('hr-phone-sheet'),
                explorer: document.querySelector('.file-explorer'),
                isOpen: function () { return !!state.sheet; },
                close: closeSheet,
                closePx: SHEET_CLOSE_PX
            });
        }
        if (window.PhoneChatStrip && typeof window.PhoneChatStrip.mount === 'function') {
            window.PhoneChatStrip.mount();
        }
    }

    /* ---------------------------------------------------------------- tabs */

    /* >>> THE SCROLL POSITION IS KEPT BY THE STYLESHEET, NOT BY THIS FILE. <<<
     *
     * phone-shell.css takes the off-tab chat away with `visibility: hidden`,
     * never `display: none`. A visibility-hidden element keeps its layout and
     * keeps its scroll position; a display-none element loses both, and comes
     * back at zero. So preserving the position across a tab switch is a
     * consequence of how the pane is hidden, and there is nothing for JS to do.
     *
     * This file did once carry the obvious thing -- record scrollTop on the way
     * out, put it back on the way in. Three shapes of it were written and
     * MEASURED, and the measurements retired all three:
     *
     *   - A plain `scrollTop =` ANIMATED, because the thread is styled
     *     scroll-behavior: smooth, so every return whooshed down the thread.
     *   - Reading the position continuously and putting it back landed the
     *     thread 48 px off: the reader had caught a transient mid-layout value
     *     and the writer faithfully restored it. The 48 px was the restore's
     *     own doing; with the restore gone the position is exact.
     *   - Re-asserting the position for 200 ms to outlast late layout dragged
     *     the thread back out from under anything that scrolled inside that
     *     window -- caught when it kept undoing a test's own scroll.
     *
     * Removing the thing scored the same as the correct version of it in every
     * measurement (verification/2026-09-16-phonelayout-mutation-proofs.py): code that
     * cannot be shown to do anything is not a safety net, it is a place for the
     * next bug to live. What guards the behaviour is the `visibility` line and
     * the test that fails the moment somebody changes it to `display: none`.
     */

    function show(tab) {
        if (tab === 'files') {
            openSheet('files');
            return;
        }
        if (tab === 'viewer' && !state.openFile) { tab = 'chat'; }
        if (tab === 'chat' || tab === 'viewer') { closeSheet(); }
        if (tab === state.tab) { return; }

        state.tab = tab;
        document.body.setAttribute('data-tab', tab);
        syncBar();
        publish();
    }

    function openSheet(name) {
        if (!SHEET_TITLES[name]) { return; }
        state.sheet = name;
        document.body.setAttribute('data-sheet', name);
        var title = document.getElementById('hr-sheet-title');
        if (title) { title.textContent = SHEET_TITLES[name]; }
        var sheet = document.getElementById('hr-phone-sheet');
        if (sheet) {
            sheet.setAttribute('aria-hidden', name === 'files' ? 'true' : 'false');
        }
        if (name !== 'files') { fillSheet(name); }
        if (window.PhoneSheetControls) {
            window.PhoneSheetControls.opened(SHEET_TITLES[name]);
        }
        syncBar();
    }

    /* A close the person asked for slides the sheet away first, like every
     * other way out (phone-sheet-controls.js); closeSheet is the instant one. */
    function dismissSheet() {
        if (window.PhoneSheetControls && window.PhoneSheetControls.dismiss) {
            window.PhoneSheetControls.dismiss();
        } else { closeSheet(); }
    }

    function closeSheet() {
        state.sheet = '';
        document.body.removeAttribute('data-sheet');
        var sheet = document.getElementById('hr-phone-sheet');
        if (sheet) { sheet.setAttribute('aria-hidden', 'true'); }
        var title = document.getElementById('hr-sheet-title');
        if (title) { title.textContent = ''; }
        fillSheet('');
        syncBar();
    }

    function activeLlmLabel() {
        var sel = document.getElementById('target-selector');
        if (!sel || !sel.options || sel.selectedIndex < 0) { return 'Select a model'; }
        var opt = sel.options[sel.selectedIndex];
        var text = (opt && opt.textContent) ? opt.textContent.replace(/^\s+|\s+$/g, '') : '';
        if (!text || sel.value === '__none__') { return 'Select a model'; }
        return text;
    }

    function fillModeSheet(body, footer) {
        var current = window.interactionMode;
        var list = (window.ModeCatalogue && typeof window.ModeCatalogue.renderModeList === 'function')
            ? window.ModeCatalogue.renderModeList(current) : '';
        body.innerHTML = '<div class="hr-mode-list" role="listbox" aria-label="Interaction mode">'
            + list + '</div>';
        if (footer) { footer.textContent = 'Active LLM · ' + activeLlmLabel(); }
        body.onclick = function (event) {
            var item = event.target.closest ? event.target.closest('.mch-mode-item') : null;
            if (!item) { return; }
            var id = item.getAttribute('data-mode-id');
            if (!id) { return; }
            closeSheet();
            if (typeof window.setInteractionMode === 'function') {
                window.setInteractionMode(id);
            }
        };
    }

    function fillSheet(name) {
        var body = document.getElementById('hr-sheet-body');
        var footer = document.getElementById('hr-sheet-footer');
        if (!body) { return; }
        /* Files is the existing .file-explorer, CSS-rehomed, never a child
         * of this node. innerHTML below would delete that same node, and
         * desktop at 1280 would wait forever for [data-path] rows. */
        if (body.querySelector('.file-explorer')) { return; }
        body.onclick = null;
        if (footer) { footer.textContent = ''; }
        if (name !== 'settings' && window.SettingsPhoneSheet
            && typeof window.SettingsPhoneSheet.unmount === 'function') {
            window.SettingsPhoneSheet.unmount();
        }
        if (name === 'mode') {
            fillModeSheet(body, footer);
            return;
        }
        if (name === 'model') {
            fillModelSheet(body);
            return;
        }
        if (name === 'settings') {
            fillSettingsSheet(body);
            return;
        }
        body.innerHTML = '';
    }

    function fillSettingsSheet(body) {
        if (window.SettingsPhoneSheet && typeof window.SettingsPhoneSheet.unmount === 'function') {
            window.SettingsPhoneSheet.unmount();
        }
        body.innerHTML = '';
        if (window.SettingsPhoneSheet && typeof window.SettingsPhoneSheet.mount === 'function') {
            window.SettingsPhoneSheet.mount(body);
        }
    }

    function fillModelSheet(body) {
        body.innerHTML = '<div id="hr-sheet-llm"></div>';
        var slot = document.getElementById('hr-sheet-llm');
        if (slot && window.LlmControlsSection && typeof window.LlmControlsSection.mount === 'function') {
            window.LlmControlsSection.mount(slot, { role: false });   /* persona b2: Role is in Persona */
        }
        if (window.MakeupPanel && window.MakeupPanel.mountPhone) { window.MakeupPanel.mountPhone(body); } /* aimakeup b2: phone door */
    }

    function openModeSheetOrToggle() {
        var hub = window.ModeControlHub;
        if (hub && typeof hub.close === 'function') { hub.close(); }
        if (state.sheet === 'mode') { closeSheet(); }
        else { openSheet('mode'); }
    }

    function interceptModeHub() {
        var hub = window.ModeControlHub;
        if (hub && typeof hub.open === 'function' && !hub.__phoneIntercept) {
            hub.__phoneIntercept = true;
            var nativeOpen = hub.open.bind(hub);
            hub.open = function () {
                if (state.shell === 'phone') {
                    openModeSheetOrToggle();
                    return;
                }
                return nativeOpen();
            };
        }
        if (interceptModeHub.__clickBound) { return; }
        interceptModeHub.__clickBound = true;
        /* The hub button calls a closed-over open(), not window.ModeControlHub.open.
         * Capture-phase stop is what actually steals the tap on a phone. */
        document.addEventListener('click', function (event) {
            if (state.shell !== 'phone') { return; }
            var btn = event.target.closest ? event.target.closest('#mode-select') : null;
            if (!btn) { return; }
            event.preventDefault();
            event.stopImmediatePropagation();
            openModeSheetOrToggle();
        }, true);
    }

    function syncBar() {
        var buttons = document.querySelectorAll('#hr-phone-bar .hr-bar-btn');
        for (var i = 0; i < buttons.length; i++) {
            var mine = buttons[i].getAttribute('data-phone-tab') === state.sheet;
            buttons[i].setAttribute('aria-selected', mine ? 'true' : 'false');
        }
    }

    /* ------------------------------------------------------- the file tap */

    function noteOpenFile(filepath) {
        state.openFile = filepath || '';
        document.body.classList.toggle('has-open-file', !!state.openFile);
        syncBar();
    }

    function hideBigFile() { if (window.PhoneEditor) { window.PhoneEditor.hideBigFile(); } }

    /* The editor's own open, unless the person has closed the file since this
     * open began: a load that finishes after the X must not bring it back --
     * not at the end, and not for a moment on the way (the editor announces
     * the file before it finishes; the hr:activeFileChanged listener drops it). */
    function openNow(filepath, ticket) {
        landing += 1;
        return Promise.resolve(nativeOpenFileInEditor(filepath)).then(function (result) {
            if (closedAt >= ticket && window.PhoneEditor) { window.PhoneEditor.closeFile(); }
            return result;
        }).finally(function () { landing -= 1; });
    }

    /* A file tap on a phone goes through here first; on a desktop it is never
     * installed. The reopen can land AFTER the first touch (Monaco loads from the
     * network first), so a touch alone cannot tell it from a request: it
     * says so itself ({restore: true}, editor-pane.js). It never moves the
     * person, and never replaces a file they have opened since. */
    function openFileOnPhone(filepath, opts) {
        var restoring = !!(opts && opts.restore);
        if (restoring && askedForAFile) { return Promise.resolve(false); }
        if (!restoring) { askedForAFile = true; }
        /* The newest open wins: one still reading from disk when another
         * begins is dropped when its read comes back. */
        var ticket = ++openTicket;
        noteOpenFile(filepath);
        /* >>> NEVER MOVE SOMEBODY TO A SCREEN THEY DID NOT ASK FOR. <<<
         * The IDE re-opens yesterday's file a second after the page loads; on
         * a phone, switching tabs for it would take the person off the chat
         * they are reading. So before the first touch (and for any restore)
         * an open only puts the Viewer tab in the bottom bar -- one tap away,
         * announced, not imposed. After it, every open is asked for, and opens. */
        if (userHasActed && !restoring) { show('viewer'); }
        hideBigFile();

        var ext = String(filepath).split('.').pop().toLowerCase();
        /* THIS LIST IS A COPY, AND A TEST KEEPS IT ONE (ADR-072). It is
         * editor-pane.js's own imageExts + binaryExts, which are module-local
         * consts and cannot be imported from a classic script. Everything NOT
         * in it is handed to the size check as text.
         *
         * Drifting matters in one direction: a binary type added there and not
         * here would be fetched as text, and a large one would be rendered as
         * 400 lines of garbage under the large-file question. `tests/test_phone_shell.js`
         * reads both files and fails if the two sets stop matching. */
        var NOT_TEXT = ['png', 'jpg', 'jpeg', 'gif', 'bmp', 'svg', 'webp', 'ico',
            'exe', 'dll', 'bin', 'zip', 'tar', 'gz', '7z', 'rar', 'pdf', 'pyc',
            'so', 'class'];
        var textish = NOT_TEXT.indexOf(ext) === -1 && !(window.PersonaFiles && window.PersonaFiles.owns(filepath));

        if (!textish) {
            return openNow(filepath, ticket);
        }

        /* Ask how big it is before handing it to the code editor. The fetch is
         * cheap; what freezes a phone tab is a megabyte of text going into a
         * syntax highlighter, so a large file ASKS first (phone-editor.js) --
         * it never refuses. */
        return fetch('/api/files/read?path=' + encodeURIComponent(filepath) + '&t=' + Date.now())
            .then(function (response) {
                if (!response.ok) { throw new Error('read failed'); }
                return response.json();
            })
            .then(function (data) {
                /* a newer open, or the X while this check was out: stop here */
                if (ticket !== openTicket || closedAt >= ticket) { return false; }
                var content = (data && typeof data.content === 'string') ? data.content : '';
                var editor = window.PhoneEditor;
                if (editor && content.length > editor.BIG_FILE_BYTES
                    && editor.offerBigFile(filepath, content, nativeOpenFileInEditor)) {
                    var tab = document.getElementById('active-tab-name');
                    if (tab) {
                        tab.textContent = filepath.split('/').pop();
                        tab.setAttribute('data-full-path', filepath);
                    }
                    return true;
                }
                return openNow(filepath, ticket);
            })
            .catch(function () {
                /* The size check is an optimisation, not a gate. If it fails,
                 * the normal path still runs and the person still gets their
                 * file. */
                if (ticket !== openTicket || closedAt >= ticket) { return false; }
                return openNow(filepath, ticket);
            });
    }

    function installFileTap() {
        if (nativeOpenFileInEditor) { return true; }
        if (typeof window.openFileInEditor !== 'function') { return false; }
        nativeOpenFileInEditor = window.openFileInEditor;
        window.openFileInEditor = function (filepath, opts) {
            if (state.shell !== 'phone') { return nativeOpenFileInEditor(filepath); }
            return openFileOnPhone(filepath, opts);
        };
        /* Kept reachable so the wrapper can be proven to be a wrapper and not
         * a replacement. */
        window.PhoneShell.__nativeOpenFileInEditor = nativeOpenFileInEditor;
        return true;
    }

    /* editor-pane.js is a deferred module. evaluate() can run before it
     * assigns window.openFileInEditor, and a one-shot install then never
     * retries because the shell is already 'phone'. Poll until the wrap
     * lands or the layout leaves the phone. */
    var fileTapRetryTimer = null;
    function retryFileTapInstall() {
        if (fileTapRetryTimer || nativeOpenFileInEditor) { return; }
        fileTapRetryTimer = setInterval(function () {
            if (installFileTap() || state.shell !== 'phone') {
                clearInterval(fileTapRetryTimer);
                fileTapRetryTimer = null;
            }
        }, 50);
    }

    /* ------------------------------------------------- the code editor */

    /* Minimap off, wrapping on, folding ON with the arrows always drawn
     * (phone-editor.js); re-run on every shell change and file open, because
     * the editor is created lazily. */
    function tuneEditor() { if (window.PhoneEditor) { window.PhoneEditor.tune(); } }

    /* ------------------------------------------------------- the keyboard */

    /* --hr-kb-inset is how much of the bottom of the screen is covered right
     * now. visualViewport is the only thing that knows; Android and iOS
     * disagree about everything else (plan decision 5). */
    function syncKeyboardInset() {
        var vv = window.visualViewport;
        if (!vv) { return; }
        /* A PINCH also shrinks the visual viewport, and a pinch is not a
         * keyboard. Zoomed in, this formula would report hundreds of pixels of
         * "keyboard" and shove the composer off the screen -- so above 1x it
         * reports nothing and the layout is left alone. */
        if (vv.scale > 1.01) { setInset(0); return; }
        var covered = window.innerHeight - (vv.height + vv.offsetTop);
        setInset(covered > 0 ? Math.round(covered) : 0);
    }

    function setInset(pixels) {
        document.documentElement.style.setProperty('--hr-kb-inset', pixels + 'px');
    }

    /* ---------------------------------------------------------- the notice */

    function notice(text, ms) {
        var node = document.getElementById('hr-phone-notice');
        if (!node) { return; }
        node.textContent = text;
        node.classList.add('is-showing');
        if (noticeTimer) { clearTimeout(noticeTimer); }
        noticeTimer = setTimeout(function () {
            node.classList.remove('is-showing');
            noticeTimer = null;
        }, ms || 4000);
    }

    /* A phone browser drops a long connection while the tab is in the
     * background and does not always say so: the EventSource can still read as
     * OPEN over a socket that is dead. So the test is BOTH -- the handler says
     * it is closed, or nothing has arrived for long enough that a live stream
     * would have said something. Either way the person is told, because a
     * frozen stream presented as live is the failure this guards.
     *
     * external-stream-handler.js is not edited for this. It already publishes
     * `hyperrelay:external_stream_event` on the document and already exposes
     * connect() and isConnected() on window._externalStreamHandler, so the
     * whole behaviour is reachable from out here. */
    function onVisible() {
        if (document.visibilityState !== 'visible') { return; }
        var handler = window._externalStreamHandler;
        if (!handler || typeof handler.connect !== 'function') { return; }

        var closed = typeof handler.isConnected === 'function' && !handler.isConnected();
        var stale = lastStreamEventAt > 0 && (Date.now() - lastStreamEventAt) > STALE_STREAM_MS;
        if (!closed && !stale) { return; }

        try { handler.connect(); } catch (err) { /* the notice is still owed */ }
        notice('Reconnected. The chat may have missed a moment while the screen was off.');
    }

    /* -------------------------------------------------------- the shell it */

    function evaluate() {
        var isPhone = mql ? mql.matches : false;
        var next = isPhone ? 'phone' : 'desktop';
        if (next === state.shell) { return; }
        state.shell = next;

        if (isPhone) {
            document.body.setAttribute('data-shell', 'phone');
            buildChrome();
            installFileTap();
            retryFileTapInstall();
            state.tab = null;
            show('chat');
            syncKeyboardInset();
            tuneEditor();
        } else {
            /* Back to the desktop layout: every attribute this file wrote is
             * removed, so the desktop CSS is exactly what it was. The wrapper
             * around openFileInEditor stays installed and becomes a pass-
             * through, because uninstalling it would clobber anything else
             * that wrapped it after we did. */
            document.body.removeAttribute('data-shell');
            document.body.removeAttribute('data-tab');
            document.body.removeAttribute('data-sheet');
            document.body.classList.remove('has-open-file');
            setInset(0);
            hideBigFile();
            state.tab = 'chat';
            state.sheet = '';
            tuneEditor();
        }
        publish();
    }

    function publish() {
        listeners.slice().forEach(function (fn) {
            try { fn({ shell: state.shell, tab: state.tab, openFile: state.openFile }); }
            catch (err) { console.warn('[phone shell] listener failed', err); }
        });
    }

    /* ---------------------------------------------------------------- boot */

    window.PhoneShell = {
        query: PHONE_QUERY,
        isPhone: function () { return state.shell === 'phone'; },
        tab: function () { return state.tab; },
        openFile: function () { return state.openFile; },
        show: show,
        openSheet: openSheet,
        closeSheet: closeSheet,
        dismissSheet: dismissSheet,
        sheet: function () { return state.sheet || ''; },
        notice: notice,
        /* the tests drive file opens without a finger; this is how they say
         * "treat what follows as something the person asked for" */
        __markUserActed: function () { userHasActed = true; },
        /* phone-editor.js calls this when the person closes the file. */
        dropPendingOpens: function () { closedAt = openTicket; },
        refresh: evaluate,
        onChange: function (fn) { if (typeof fn === 'function') { listeners.push(fn); } },
        /* named for the tests, which have to be able to drive a shell that a
         * headless browser has no keyboard to open */
        __syncKeyboardInset: syncKeyboardInset,
        __onVisible: onVisible
    };

    function boot() {
        mql = window.matchMedia(PHONE_QUERY);
        if (typeof mql.addEventListener === 'function') {
            mql.addEventListener('change', evaluate);
        } else if (typeof mql.addListener === 'function') {
            mql.addListener(evaluate);      /* older WebKit */
        }

        /* Rotation: the media query fires on its own when the width crosses a
         * breakpoint, but a rotation that stays inside one breakpoint still
         * changes the height the shell is sized to. Unsaved text survives
         * because nothing here re-renders a pane -- only attributes change
         * (plan edge case 4). */
        window.addEventListener('orientationchange', function () {
            setTimeout(function () { evaluate(); syncKeyboardInset(); }, 50);
        });

        if (window.visualViewport) {
            window.visualViewport.addEventListener('resize', syncKeyboardInset);
            window.visualViewport.addEventListener('scroll', syncKeyboardInset);
        }

        /* Capture phase, so this is true before the tapped thing's own handler
         * runs. `click` is in the list because that is what a tap on a file row
         * actually delivers. */
        ['pointerdown', 'touchstart', 'click', 'keydown'].forEach(function (type) {
            document.addEventListener(type, function () { userHasActed = true; },
                { capture: true, passive: true });
        });

        document.addEventListener('visibilitychange', onVisible);
        document.addEventListener('hyperrelay:external_stream_event', function () {
            lastStreamEventAt = Date.now();
        });

        /* A file opened by anything at all -- the explorer, a chat link, the
         * reload restore -- moves the Viewer tab into the bar. editor-pane.js
         * already announced this; it now carries the path with it. */
        document.addEventListener('hr:activeFileChanged', function (event) {
            var detail = event && event.detail;
            if (detail && typeof detail.path === 'string') {
                if (detail.path && landing > 0 && closedAt >= openTicket) { return; }
                /* An EMPTY path is a statement, not a missing value: the open
                 * file failed to load and the tab was cleared, so the Viewer
                 * tab goes away instead of pointing at nothing. */
                noteOpenFile(detail.path);
                if (!detail.path && state.tab === 'viewer') { show('chat'); }
                tuneEditor();
                return;
            }
            /* No detail at all: an older dispatcher, or something else in the
             * IDE reusing the event. Fall back to the tab element. */
            var tab = document.getElementById('active-tab-name');
            var path = (tab && tab.getAttribute('data-full-path')) || '';
            if (path) { noteOpenFile(path); }
            tuneEditor();
        });

        interceptModeHub();
        evaluate();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
