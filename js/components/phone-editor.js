/*
 * phone-editor.js -- the code editor, on a phone, with nothing taken away.
 *
 * Plan: docs/PLANS/ide-phone/2026-09-23-phoneparity-the-phone-is-the-desktop.md
 *       (phoneparity-ui; census rows 7, 8 and 10:
 *       docs/superpowers/handbacks/2026-09-24-phoneparity-ui/census.md)
 *
 * Lifted out of phone-shell.js (which was past the 700-line mark) when this
 * slice touched it. Three things, all about the open file:
 *
 *   1. A LARGE FILE ASKS, IT DOES NOT REFUSE. Over 256 KB the phone used to
 *      show the first 400 lines and send the person to the computer. Now it
 *      says the file is large, shows those lines, and offers one button:
 *      "Open it anyway". Pressed, the file goes into the real editor and is
 *      edited and saved like any other. The question stays because a
 *      megabyte in a syntax highlighter can freeze a small phone for
 *      seconds; the person decides, not the IDE.
 *   2. FOLDING IS ON. The fold arrows are drawn all the time, because a
 *      phone has no hover to reveal them.
 *   3. THE TAB'S X CLOSES THE FILE on the phone. Unsaved edits are not
 *      thrown away: the editor keeps them, and the phone says so.
 *
 * phone-shell.js still decides WHEN a file is large (it owns the file tap);
 * this file decides what the person sees and what the buttons do.
 */
(function () {
    'use strict';

    /* Past this the phone asks first. 256 KB is roughly a 6000-line file. */
    var BIG_FILE_BYTES = 256 * 1024;
    var PREVIEW_LINES = 400;

    var pendingPath = '';
    var openNative = null;
    var noticeFn = null;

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

    function isPhone() {
        return !!(window.PhoneShell && window.PhoneShell.isPhone());
    }

    function say(text) {
        if (typeof noticeFn === 'function') { noticeFn(text); }
    }

    /* ------------------------------------------------------- the big file */

    function buildPanel(editorBody) {
        if (!editorBody || document.getElementById('hr-phone-bigfile')) { return; }
        var open = el('button', {
            id: 'hr-bigfile-open',
            type: 'button',
            class: 'hr-bigfile-open'
        }, [el('span', { text: 'Open it anyway' })]);
        open.addEventListener('click', openAnyway);
        editorBody.appendChild(el('div', {
            id: 'hr-phone-bigfile',
            role: 'region',
            'aria-labelledby': 'hr-bigfile-title'
        }, [
            el('div', { class: 'hr-bigfile-ask' }, [
                el('p', { id: 'hr-bigfile-title', class: 'hr-bigfile-title',
                          text: 'This file is large -- open it anyway?' }),
                el('p', { class: 'hr-bigfile-note', id: 'hr-bigfile-note' }),
                open,
                el('p', { id: 'hr-bigfile-status', class: 'hr-bigfile-status',
                          role: 'status', 'aria-live': 'polite' })
            ]),
            el('pre', { class: 'hr-bigfile-body', id: 'hr-bigfile-body' })
        ]));
    }

    function setBusy(busy) {
        var button = document.getElementById('hr-bigfile-open');
        if (!button) { return; }
        button.disabled = !!busy;
        button.setAttribute('aria-busy', busy ? 'true' : 'false');
        button.firstChild.textContent = busy ? 'Opening...' : 'Open it anyway';
    }

    /* While the question is up the editor underneath still holds the LAST
     * file, so Save would save that one under this file's name in the tab.
     * Save waits for the answer; only a hold this file placed is lifted. */
    function holdSave(hold) {
        var save = document.getElementById('save-file-btn');
        if (!save) { return; }
        if (hold) {
            save.disabled = true;
            save.setAttribute('data-bigfile-hold', '1');
            save.setAttribute('aria-disabled', 'true');
        } else if (save.getAttribute('data-bigfile-hold')) {
            save.disabled = false;
            save.removeAttribute('data-bigfile-hold');
            save.removeAttribute('aria-disabled');
        }
    }

    function setBreadcrumb(path) {
        var crumb = document.getElementById('breadcrumb-path');
        if (crumb) { crumb.textContent = path ? path.replace(/\//g, ' > ') : 'No file open'; }
    }

    function hideBigFile() {
        var panel = document.getElementById('hr-phone-bigfile');
        if (panel) { panel.classList.remove('is-showing'); }
        pendingPath = '';
        setBusy(false);
        holdSave(false);
    }

    function kb(bytes) {
        return Math.round(bytes / 1024).toLocaleString('en-US');
    }

    /* Returns true when the question is on screen. openFn is the editor's own
     * open (phone-shell.js hands over the unwrapped one). */
    function offerBigFile(filepath, content, openFn) {
        var panel = document.getElementById('hr-phone-bigfile');
        var note = document.getElementById('hr-bigfile-note');
        var body = document.getElementById('hr-bigfile-body');
        var status = document.getElementById('hr-bigfile-status');
        if (!panel || !note || !body) { return false; }
        var lines = String(content).split('\n');
        var shown = lines.slice(0, PREVIEW_LINES);
        /* textContent, not innerHTML: somebody's source file, text all the way. */
        body.textContent = shown.join('\n');
        note.textContent = 'It is ' + kb(content.length) + ' KB and '
            + lines.length.toLocaleString('en-US') + ' lines, so editing may be slow on a phone. '
            + 'The first ' + shown.length + ' lines are below.';
        if (status) { status.textContent = ''; }
        pendingPath = filepath;
        openNative = openFn;
        setBusy(false);
        setBreadcrumb(filepath);
        holdSave(true);
        /* The Welcome screen goes when a file opens (editor-pane.js); the
         * question comes up before the file does, so it goes now -- or it
         * sits over the question and its button. */
        if (window.welcomeOverlay && typeof window.welcomeOverlay.hide === 'function') {
            window.welcomeOverlay.hide();
        }
        panel.classList.add('is-showing');
        return true;
    }

    /* Async-start: the button says "Opening..." while the editor loads the
     * file, the panel goes away when it has, and a failure is said in the
     * panel with the button back to try again. */
    function openAnyway() {
        var path = pendingPath;
        if (!path || typeof openNative !== 'function') { return; }
        setBusy(true);
        Promise.resolve()
            .then(function () { return openNative(path); })
            .then(function (ok) {
                if (ok === false) { throw new Error('open failed'); }
                hideBigFile();
                tune();
            })
            .catch(function (err) {
                console.warn('[phone editor] could not open the large file', err);
                setBusy(false);
                var status = document.getElementById('hr-bigfile-status');
                if (status) { status.textContent = 'It did not open. Try again.'; }
            });
    }

    /* ------------------------------------------------------- the editor */

    /* The minimap and the overview ruler stay off on a phone (census rows 26
     * and 27: a 32 px thumbnail of a 390 px screen); wrapping is on so a line
     * never runs off the side. Folding is ON, with the arrows always drawn. */
    function tune() {
        var editor = window.editorInstance;
        if (!editor || typeof editor.updateOptions !== 'function') { return; }
        var phone = isPhone();
        try {
            editor.updateOptions({
                minimap: { enabled: !phone, scale: 0.75 },
                wordWrap: phone ? 'on' : 'off',
                scrollbar: phone
                    ? { verticalScrollbarSize: 14, horizontalScrollbarSize: 14 }
                    : { verticalScrollbarSize: 10, horizontalScrollbarSize: 10 },
                overviewRulerLanes: phone ? 0 : 3,
                folding: true,
                showFoldingControls: phone ? 'always' : 'mouseover'
            });
        } catch (err) {
            console.warn('[phone editor] could not re-tune the editor', err);
        }
        syncCloseControl();
    }

    /* ------------------------------------------------------ the tab's X */

    function closeControl() {
        return document.querySelector('.editor-pane .editor-tab .tab-close');
    }

    /* The X is an icon on the PC with nothing behind it (census row 10), so it
     * only becomes a button while the phone layout is on screen. */
    function syncCloseControl() {
        var x = closeControl();
        if (!x) { return; }
        if (isPhone()) {
            x.setAttribute('role', 'button');
            x.setAttribute('tabindex', '0');
            x.setAttribute('aria-label', 'Close file');
        } else {
            x.removeAttribute('role');
            x.removeAttribute('tabindex');
            x.removeAttribute('aria-label');
        }
    }

    function closeFile() {
        if (window.PhoneShell && typeof window.PhoneShell.dropPendingOpens === 'function') {
            window.PhoneShell.dropPendingOpens();
        }
        var tab = document.getElementById('active-tab-name');
        var path = (tab && tab.getAttribute('data-full-path')) || '';
        var entry = (path && typeof window.getOpenMonacoEntry === 'function')
            ? window.getOpenMonacoEntry(path) : null;
        hideBigFile();
        if (tab) {
            tab.textContent = 'Welcome';
            tab.removeAttribute('data-full-path');
        }
        setBreadcrumb('');
        /* The same announcement the editor makes when a file goes away: the
         * phone shell drops its Viewer and returns to the chat on it. */
        document.dispatchEvent(new CustomEvent('hr:activeFileChanged', { detail: { path: '' } }));
        /* Closed means closed: the IDE reopens the last file after a reload,
         * so it forgets this one (the back arrow only leaves; it keeps it). */
        fetch('/api/project/ui-state', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ lastOpenFile: '' })
        }).catch(function () {});
        if (entry && entry.dirty) {
            say('Closed. Your unsaved changes are kept -- open the file again to save them.');
        }
    }

    function bindClose() {
        var x = closeControl();
        if (!x || x.__phoneClose) { return; }
        x.__phoneClose = true;
        x.addEventListener('click', function (event) {
            if (!isPhone()) { return; }
            event.stopPropagation();
            closeFile();
        });
        x.addEventListener('keydown', function (event) {
            if (!isPhone()) { return; }
            if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault();
                closeFile();
            }
        });
        syncCloseControl();
    }

    window.PhoneEditor = {
        BIG_FILE_BYTES: BIG_FILE_BYTES,
        install: function (opts) {
            noticeFn = opts && opts.notice;
            buildPanel(opts && opts.editorBody);
            bindClose();
        },
        offerBigFile: offerBigFile,
        hideBigFile: hideBigFile,
        tune: tune,
        closeFile: closeFile
    };
})();
