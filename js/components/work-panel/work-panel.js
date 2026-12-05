/**
 * toolsfirst S4 -- the work panel: the open chat's to-do list (todo_write) and every
 * program the AI runs in the background (S3's bg_tasks), live on desktop and phone,
 * with Stop on a running task.
 *
 *   desktop  #work-panel, a strip in the chat column between the messages and the
 *            composer: never over either. Its head shuts it to one line of counts
 *            (the choice kept by this browser, localStorage 'hr-work-panel-open').
 *   phone    the same head is a chip above the composer; it opens #wp-sheet, a bottom
 *            sheet with one close (and Escape, and the scrim).
 *   hidden   when the chat has no to-dos and no tasks, or the server knows no such
 *            chat (404) or has no project open (503).
 *
 * Live by refetch: a chat-sync `work_changed` event for the open chat (ChatSync.listen)
 * reads GET /api/work/snapshot again -- a burst folds into one read, and an event that
 * lands during a read asks for exactly one more after it. Opening a chat, a reload, a
 * wake and a reconnect read it too. The snapshot is the only truth; the page keeps no
 * second store. Stop is one tap (POST /api/work/stop): "Stopping..." until the server
 * answers, then the row's own words; a second tap while it runs sends nothing.
 * Output is drawn as text (textContent), never HTML.
 *
 * Model: work-panel-model.js. Guide: docs/Master-Project-Guide/rebuild/frontend/work-panel.md
 */
(function () {
    'use strict';
    var M = window.WorkPanelModel;
    var OPEN_KEY = 'hr-work-panel-open';
    var BURST_MS = 150;       // events closer than this are one change: one read
    var TICK_MS = 15000;      // "Running for N min" follows the clock between reads
    var NOTE_MS = 10000;      // a Stop note stays this long on its row

    var S = {
        chat: '', gen: 0, data: null, fetchedAt: 0, error: '',
        inflight: false, again: false, timer: 0,
        expanded: {}, stopping: {}, notes: {}, noteTimers: {},
        open: readOpen(), sheet: false
    };
    var els = {};

    /* ------------------------------------------------------------ small helpers */
    function h(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }
    function icon(cls) {
        var i = h('i', cls);
        i.setAttribute('aria-hidden', 'true');
        return i;
    }
    function readOpen() {
        try { return localStorage.getItem(OPEN_KEY) !== '0'; } catch (e) { return true; }
    }
    function saveOpen() {
        try { localStorage.setItem(OPEN_KEY, S.open ? '1' : '0'); } catch (e) { /* private mode: kept for this page */ }
    }
    function chatKey(name) {
        var s = String(name || 'default.json').split(/[\\/]/).pop();
        return /\.json$/.test(s) ? s : s + '.json';
    }
    function isPhone() {
        return !!(window.PhoneShell && typeof window.PhoneShell.isPhone === 'function' && window.PhoneShell.isPhone());
    }
    function announce(text) {
        if (els.live) els.live.textContent = text || '';
    }
    function sinceFetch() {
        return S.fetchedAt ? (Date.now() - S.fetchedAt) / 1000 : 0;
    }

    /* ------------------------------------------------------------ reading the snapshot */
    function schedule() {
        if (S.timer) return;
        S.timer = setTimeout(function () { S.timer = 0; refresh(); }, BURST_MS);
    }

    // A request that never settles (a phone waking on a half-dead socket) would hold
    // S.inflight or a Stop forever; both calls give up after FETCH_MS (cq review fold).
    var FETCH_MS = 15000;
    function timedFetch(url, opts) {
        opts = opts || {};
        if (typeof AbortController !== 'function') return window.fetch(url, opts);
        var ctl = new AbortController();
        var t = setTimeout(function () { ctl.abort(); }, window.__wpFetchMs || FETCH_MS);
        opts.signal = ctl.signal;
        return window.fetch(url, opts).then(function (res) { clearTimeout(t); return res; },
            function (err) { clearTimeout(t); throw err; });
    }

    function refresh() {
        if (!S.chat) return;
        if (S.inflight) { S.again = true; return; }
        var gen = S.gen;
        S.inflight = true;
        timedFetch('/api/work/snapshot?chat=' + encodeURIComponent(S.chat), { cache: 'no-store' })
            .then(function (res) {
                return res.json().then(function (body) { return { status: res.status, body: body }; },
                    function () { return { status: res.status, body: null }; });
            })
            .then(function (r) { if (gen === S.gen) take(r); },
                function (err) { if (gen === S.gen) failed(err); })
            .then(function () {
                if (gen !== S.gen) return;
                S.inflight = false;
                if (S.again) { S.again = false; refresh(); }
            });
    }

    function take(r) {
        if (r.status === 404 || r.status === 503 || r.status === 400) {
            S.data = null; S.error = '';          // no such chat here: nothing to show
            draw();
            return;
        }
        var snap = r.status === 200 ? M.readSnapshot(r.body) : { ok: false };
        if (!snap.ok) { failed(new Error('snapshot ' + r.status)); return; }
        S.data = snap;
        S.fetchedAt = Date.now();
        S.error = '';
        draw();
    }

    function failed(err) {
        if (window.console && console.warn) console.warn('[WorkPanel] the work snapshot could not be read:', err);
        S.error = S.data ? 'refresh' : 'read';
        draw();
    }

    function setChat(name) {
        var chat = chatKey(name);
        if (chat !== S.chat) {
            S.chat = chat;
            S.gen += 1;
            S.data = null; S.error = ''; S.inflight = false; S.again = false;
            if (S.timer) { clearTimeout(S.timer); S.timer = 0; }
            S.expanded = {}; S.stopping = {}; S.notes = {};
            closeSheet(false);
            draw();
        }
        refresh();
    }

    /* ------------------------------------------------------------ Stop */
    function setNote(id, text) {
        if (S.noteTimers[id]) clearTimeout(S.noteTimers[id]);
        if (!text) { delete S.notes[id]; return; }
        S.notes[id] = text;
        S.noteTimers[id] = setTimeout(function () {
            if (S.notes[id] === text) { delete S.notes[id]; draw(); }
        }, NOTE_MS);
    }

    function stop(id) {
        if (S.stopping[id]) return;               // a double tap sends one Stop
        var gen = S.gen;
        S.stopping[id] = true;
        setNote(id, '');
        announce('Stopping...');
        draw();
        timedFetch('/api/work/stop', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ chat: S.chat, task_id: id })
        }).then(function (res) {
            return res.json().then(function (body) { return { status: res.status, body: body }; },
                function () { return { status: res.status, body: null }; });
        }).then(function (r) {
            if (gen !== S.gen) return;
            delete S.stopping[id];
            if (r.status === 200 && r.body && r.body.ok) {
                var note = M.stopWords(r.body.result);
                setNote(id, note);
                putTask(r.body.task);
                announce(note || (r.body.task ? M.taskRow(r.body.task, 0).words : 'Stopped'));
                draw();
                schedule();
            } else if (r.status === 404) {
                setNote(id, 'This task is gone.');
                announce('This task is gone.');
                draw();
                schedule();
            } else {
                stopFailed(id, new Error('stop ' + r.status));
            }
        }, function (err) {
            if (gen !== S.gen) return;
            delete S.stopping[id];
            stopFailed(id, err);
        });
    }

    function stopFailed(id, err) {
        if (window.console && console.warn) console.warn('[WorkPanel] Stop failed:', err);
        setNote(id, 'Could not stop it. Try again.');
        announce('Could not stop it. Try again.');
        draw();
    }

    // The Stop answer carries the task as it is now: drawn at once, the read confirms it.
    function putTask(task) {
        if (!task || !S.data || typeof task.id !== 'string') return;
        for (var i = 0; i < S.data.tasks.length; i++) {
            if (S.data.tasks[i].id === task.id) {
                var t = Object.assign({}, task);
                t.run_seconds = (Number(task.run_seconds) || 0) - sinceFetch();
                S.data.tasks[i] = t;
                return;
            }
        }
    }

    /* ------------------------------------------------------------ drawing */
    function todoMark(status) {
        if (status === 'completed') return icon('wp-mark fa-solid fa-circle-check');
        if (status === 'in_progress') return icon('wp-mark fa-solid fa-circle-half-stroke');
        return icon('wp-mark fa-regular fa-circle');
    }

    function drawTodos(host, todos) {
        var done = todos.filter(function (t) { return t.status === 'completed'; }).length;
        var sec = h('section', 'wp-sec');
        var sub = h('h3', 'wp-sub', 'To-dos ');
        sub.appendChild(h('span', 'wp-sub-count', done + ' of ' + todos.length + ' done'));
        sec.appendChild(sub);
        var meter = h('div', 'wp-meter');
        meter.setAttribute('aria-hidden', 'true');
        var fill = h('i');
        fill.style.width = (todos.length ? (done / todos.length) * 100 : 0) + '%';
        meter.appendChild(fill);
        sec.appendChild(meter);
        var list = h('ol', 'wp-todos');
        todos.forEach(function (t) {
            var li = h('li', 'wp-todo');
            li.dataset.status = t.status;
            li.appendChild(todoMark(t.status));
            li.appendChild(h('span', 'wp-todo-text', t.text));
            li.appendChild(h('span', 'wp-sr', ' (' + t.words + ')'));
            list.appendChild(li);
        });
        sec.appendChild(list);
        host.appendChild(sec);
    }

    function drawTask(list, task) {
        var row = M.taskRow(task, sinceFetch());
        var open = !!S.expanded[row.id];
        var li = h('li', 'wp-task');
        li.dataset.taskId = row.id;
        li.dataset.state = row.state;
        if (row.state === 'exited' && task.exit_code !== 0) li.dataset.failed = '1';
        var line = h('div', 'wp-task-row');
        var toggle = h('button', 'wp-task-toggle');
        toggle.type = 'button';
        toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
        toggle.dataset.focusKey = 'toggle:' + row.id;
        toggle.title = open ? 'Hide the command and its last lines' : 'Show the whole command and its last lines';
        toggle.appendChild(icon('wp-caret fa-solid fa-chevron-right'));
        toggle.appendChild(h('code', 'wp-cmd', row.shortCommand || '(no command)'));
        toggle.appendChild(h('span', 'wp-state', row.words));
        line.appendChild(toggle);
        if (row.canStop || S.stopping[row.id]) {
            var busy = !!S.stopping[row.id];
            var btn = h('button', 'wp-stop');
            btn.type = 'button';
            btn.dataset.focusKey = 'stop:' + row.id;
            // aria-disabled, not disabled: the button keeps its focus while it works, and
            // stop()'s in-flight guard is the one place a second tap is refused.
            if (busy) btn.setAttribute('aria-disabled', 'true');
            btn.setAttribute('aria-label', busy ? 'Stopping ' + row.shortCommand : 'Stop ' + row.shortCommand);
            btn.textContent = busy ? 'Stopping...' : 'Stop';
            line.appendChild(btn);
        }
        li.appendChild(line);
        if (S.notes[row.id]) li.appendChild(h('p', 'wp-note', S.notes[row.id]));
        if (open) {
            var more = h('div', 'wp-more');
            more.appendChild(h('code', 'wp-cmd-full', row.command));
            if (row.noOutput) more.appendChild(h('p', 'wp-empty-out', 'No output yet'));
            else more.appendChild(h('pre', 'wp-lines', row.lines));   // text, never HTML
            if (row.dropWords) more.appendChild(h('p', 'wp-drop', row.dropWords));
            li.appendChild(more);
        }
        list.appendChild(li);
    }

    function drawTasks(host, tasks) {
        var running = tasks.filter(function (t) { return t.state === 'running'; }).length;
        var sec = h('section', 'wp-sec');
        var sub = h('h3', 'wp-sub', 'Background tasks ');
        sub.appendChild(h('span', 'wp-sub-count', running ? running + ' running' : 'none running'));
        sec.appendChild(sub);
        var list = h('ul', 'wp-tasks');
        tasks.forEach(function (t) { drawTask(list, t); });
        sec.appendChild(list);
        host.appendChild(sec);
    }

    function drawBody(host) {
        var keep = host.scrollTop;
        var focused = document.activeElement && host.contains(document.activeElement)
            ? document.activeElement.dataset.focusKey : '';
        host.replaceChildren();
        var err = h('div', 'wp-error');
        err.setAttribute('role', 'alert');
        err.hidden = !S.error;
        if (S.error) {
            err.appendChild(h('span', 'wp-error-text', S.error === 'refresh'
                ? 'Could not refresh this chat\'s work.' : 'Could not read this chat\'s work.'));
            var retry = h('button', 'wp-retry', 'Try again');
            retry.type = 'button';
            retry.dataset.focusKey = 'retry';
            err.appendChild(retry);
        }
        host.appendChild(err);
        if (S.data && S.data.todos.length) drawTodos(host, S.data.todos);
        if (S.data && S.data.tasks.length) drawTasks(host, S.data.tasks);
        host.scrollTop = keep;
        if (focused) {
            // a Stop that is gone (its task ended) hands the focus to its own row
            var again = host.querySelector('[data-focus-key="' + focused + '"]')
                || host.querySelector('[data-focus-key="' + focused.replace(/^stop:/, 'toggle:') + '"]');
            if (again) again.focus();
        }
    }

    function draw() {
        if (!els.root) return;
        var show = !!S.error || !!(S.data && !S.data.empty);
        els.root.hidden = !show;
        if (!show) {
            var inside = !!(els.sheet && els.sheet.contains(document.activeElement));
            closeSheet(false);
            if (inside) {                 // the chip is hidden too: the composer takes focus
                var composer = document.getElementById('prompt-input');
                if (composer) composer.focus();
            }
        }
        var phone = isPhone();
        if (S.sheet && !phone) closeSheet(false);
        els.root.dataset.open = S.open ? '1' : '0';
        els.head.setAttribute('aria-expanded', phone ? String(S.sheet) : String(S.open));
        if (phone) els.head.setAttribute('aria-haspopup', 'dialog');
        else els.head.removeAttribute('aria-haspopup');
        var sum = S.data ? M.summary(S.data) : '';
        els.summary.textContent = sum || (S.error ? 'could not be read' : '');
        els.dot.hidden = !(S.data && S.data.tasks.some(function (t) { return t.state === 'running'; }));
        drawBody(els.body);
        if (S.sheet) {
            drawBody(els.sheetBody);
            els.sheetSum.textContent = sum;
        }
        tick(true);
    }

    // The running rows' words follow the clock between reads; nothing else redraws.
    function tick(arm) {
        if (S.tickTimer) { clearTimeout(S.tickTimer); S.tickTimer = 0; }
        var live = S.data && S.data.tasks.some(function (t) { return t.state === 'running'; });
        if (!live) return;
        if (!arm) {
            S.data.tasks.forEach(function (t) {
                if (t.state !== 'running') return;
                var words = M.taskRow(t, sinceFetch()).words;
                document.querySelectorAll('.wp-task[data-task-id="' + t.id + '"] .wp-state')
                    .forEach(function (n) { n.textContent = words; });
            });
        }
        S.tickTimer = setTimeout(function () { tick(false); }, TICK_MS);
    }

    /* ------------------------------------------------------------ the phone sheet */
    function buildSheet() {
        if (els.sheet) return;
        var scrim = h('div', 'wp-scrim');
        scrim.id = 'wp-scrim';
        scrim.hidden = true;
        scrim.addEventListener('click', function () { closeSheet(true); });
        var sheet = h('div', 'wp-sheet');
        sheet.id = 'wp-sheet';
        sheet.hidden = true;
        sheet.setAttribute('role', 'dialog');
        sheet.setAttribute('aria-modal', 'true');
        sheet.setAttribute('aria-labelledby', 'wp-sheet-title');
        var head = h('div', 'wp-sheet-head');
        var names = h('div', 'wp-sheet-names');
        var title = h('h2', 'wp-sheet-title', 'Work in this chat');
        title.id = 'wp-sheet-title';
        names.appendChild(title);
        els.sheetSum = h('span', 'wp-sheet-sum');
        names.appendChild(els.sheetSum);
        head.appendChild(names);
        var close = h('button', 'wp-sheet-close');
        close.type = 'button';
        close.setAttribute('aria-label', 'Close');
        close.appendChild(icon('fa-solid fa-xmark'));
        close.addEventListener('click', function () { closeSheet(true); });
        head.appendChild(close);
        sheet.appendChild(head);
        els.sheetBody = h('div', 'wp-body');
        els.sheetBody.addEventListener('click', onBodyClick);
        sheet.appendChild(els.sheetBody);
        document.body.appendChild(scrim);
        document.body.appendChild(sheet);
        els.sheet = sheet;
        els.scrim = scrim;
        els.close = close;
    }

    function openSheet() {
        buildSheet();
        S.sheet = true;
        els.sheet.hidden = false;
        els.scrim.hidden = false;
        draw();
        els.close.focus();
    }

    function keepTabInside(e) {
        // aria-modal: Tab wraps inside the sheet instead of reaching the page behind
        var all = els.sheet.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
        var list = Array.prototype.filter.call(all, function (n) { return !n.disabled && n.offsetParent !== null; });
        if (!list.length) return;
        var first = list[0], last = list[list.length - 1];
        if (!els.sheet.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
        else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }

    function closeSheet(returnFocus) {
        if (!S.sheet) return;
        S.sheet = false;
        if (els.sheet) { els.sheet.hidden = true; els.scrim.hidden = true; }
        if (els.head) els.head.setAttribute('aria-expanded', 'false');
        if (returnFocus && els.head) els.head.focus();
    }

    /* ------------------------------------------------------------ the person's actions */
    function onHead() {
        if (isPhone()) { openSheet(); return; }
        S.open = !S.open;
        saveOpen();
        draw();
    }

    function onBodyClick(e) {
        var btn = e.target.closest('button');
        if (!btn) return;
        if (btn.classList.contains('wp-retry')) { refresh(); return; }
        var li = btn.closest('.wp-task');
        if (!li) return;
        var id = li.dataset.taskId;
        if (btn.classList.contains('wp-stop')) { stop(id); return; }
        if (btn.classList.contains('wp-task-toggle')) {
            if (S.expanded[id]) delete S.expanded[id]; else S.expanded[id] = true;
            draw();
        }
    }

    function build() {
        var root = document.getElementById('work-panel');
        if (!root || els.root) return;
        var head = h('button', 'wp-head');
        head.type = 'button';
        head.title = 'Show or hide the AI\'s to-dos and background tasks in this chat';
        head.appendChild(icon('wp-head-icon fa-solid fa-list-check'));
        head.appendChild(h('span', 'wp-title', 'Work'));
        var dot = h('span', 'wp-dot');
        dot.setAttribute('aria-hidden', 'true');
        dot.hidden = true;
        head.appendChild(dot);
        var summary = h('span', 'wp-summary');
        head.appendChild(summary);
        head.appendChild(icon('wp-chevron fa-solid fa-chevron-down'));
        head.addEventListener('click', onHead);
        var body = h('div', 'wp-body');
        body.addEventListener('click', onBodyClick);
        var live = h('div', 'wp-live wp-sr');
        live.setAttribute('role', 'status');
        live.setAttribute('aria-live', 'polite');
        root.replaceChildren(head, body, live);
        els.root = root; els.head = head; els.summary = summary; els.dot = dot;
        els.body = body; els.live = live;
        draw();
    }

    /* ------------------------------------------------------------ wiring */
    function onEvent(event) {
        if (!event || event.type !== 'work_changed') return;
        if (chatKey(event.chat_id) !== S.chat) return;     // another chat's work
        schedule();                                       // the payload is only a hint
    }

    function init() {
        build();
        if (window.ChatSync && typeof window.ChatSync.listen === 'function') window.ChatSync.listen(onEvent);
        document.addEventListener('hyperrelay:chat-changed', function (e) {
            setChat((e && e.detail && e.detail.chat) || window.currentChat);
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && S.sheet) { e.preventDefault(); closeSheet(true); }
            else if (e.key === 'Tab' && S.sheet && els.sheet) { keepTabInside(e); }
        });
        // a page that may have missed events reads the truth again
        var again = function () { if (S.chat) schedule(); };
        document.addEventListener('hyperrelay:stream-reconnected', again);
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') again();
        });
        window.addEventListener('online', again);
        if (typeof window.currentChat === 'string' && window.currentChat) setChat(window.currentChat);
    }

    window.WorkPanel = {
        refresh: function () { refresh(); },
        open: function () { if (isPhone()) openSheet(); else { S.open = true; saveOpen(); draw(); } },
        close: function () { closeSheet(true); }
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
}());
