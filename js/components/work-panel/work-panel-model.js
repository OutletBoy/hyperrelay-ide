/**
 * toolsfirst S4 -- the work panel's model: pure, no page. The snapshot of
 * GET /api/work/snapshot (S3, server/engine_rebuild/work_store.snapshot) becomes
 * rows the view draws, every state in plain words.
 *
 *   readSnapshot(body)        -> {ok, todos: [todo row], tasks: [task row], empty}
 *                                ({ok: false} for a body that is not the snapshot)
 *   taskRow(task, extraSec)   -> one task row; *extraSec* is the time since the fetch,
 *                                so "Running for N min" follows the clock between reads
 *   summary(snap)             -> the header's one line ("1 of 2 to-dos done, 1 running")
 *   stripColour(text)         -> output as plain text: terminal colour codes and
 *                                control bytes removed, a \r progress line at its last state
 *   stopWords(result)         -> the note a Stop answer leaves on its row ("" for none)
 *
 * Guide: docs/Master-Project-Guide/rebuild/frontend/work-panel.md
 */
(function (root) {
    'use strict';

    // todo_write's statuses (server/engine_rebuild/tools/todo_write.py _ALLOWED_STATUS);
    // any other word is drawn as to do -- the list is the AI's, the page never guesses more.
    var TODO_WORDS = { pending: 'To do', in_progress: 'In progress', completed: 'Done' };
    var STOPPED_BY = {
        person: 'Stopped by you',
        ai: 'Stopped by the AI',
        'server shutdown': 'Stopped at shutdown',
        'chat deleted': 'Stopped with the chat'
    };
    var STOP_NOTES = {
        'already stopped': 'Already stopped',
        'already ended': 'Already ended',
        'still stopping': 'Still stopping...',
        checking: 'Still checking this task after a restart. Try again in a moment.'
    };
    // The longest command shown on a row; the whole command is one tap away.
    var CUT = 72;

    function isObj(v) { return !!v && typeof v === 'object' && !Array.isArray(v); }
    function str(v) { return typeof v === 'string' ? v : (v == null ? '' : String(v)); }

    // CSI (colours, cursor moves), OSC (titles; ended by BEL or ESC \), other ESC pairs,
    // then every control byte but tab and newline.
    var CSI = /\u001b\[[0-?]*[ -\/]*[@-~]/g;
    var OSC = /\u001b\][^\u0007\u001b]*(?:\u0007|\u001b\\)/g;
    var ESC = /\u001b[@-Z\\-_]/g;
    var CTRL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;

    function stripColour(text) {
        var t = str(text).replace(OSC, '').replace(CSI, '').replace(ESC, '');
        t = t.replace(/\r\n/g, '\n');
        // A progress bar rewrites its line with \r: keep what the line says last.
        t = t.split('\n').map(function (line) {
            var at = line.lastIndexOf('\r');
            return at >= 0 ? line.slice(at + 1) : line;
        }).join('\n');
        return t.replace(CTRL, '');
    }

    function durationWords(seconds) {
        var s = Math.max(0, Math.floor(Number(seconds) || 0));
        if (s < 60) return s + ' s';
        var m = Math.floor(s / 60);
        if (m < 60) return m + ' min';
        var h = Math.floor(m / 60);
        var rest = m % 60;
        return h + ' h' + (rest ? ' ' + rest + ' min' : '');
    }

    function dropWords(bytes) {
        var b = Number(bytes) || 0;
        if (b <= 0) return '';
        if (b >= 1024 * 1024) {
            var mb = Math.round((b / (1024 * 1024)) * 10) / 10;
            return mb + ' MB not kept';
        }
        return Math.max(1, Math.round(b / 1024)) + ' KB not kept';
    }

    function cutCommand(command) {
        var whole = str(command);
        var firstLine = whole.split(/\r?\n/)[0];
        var multi = firstLine.length !== whole.length;
        if (firstLine.length > CUT) return { text: firstLine.slice(0, CUT) + '...', cut: true };
        if (multi) return { text: firstLine + ' ...', cut: true };
        return { text: firstLine, cut: false };
    }

    function stateWords(task, extraSec) {
        var state = str(task.state);
        if (state === 'running') {
            return 'Running for ' + durationWords((Number(task.run_seconds) || 0) + (Number(extraSec) || 0));
        }
        if (state === 'exited') {
            return typeof task.exit_code === 'number' ? 'Ended (exit ' + task.exit_code + ')' : 'Ended';
        }
        if (state === 'stopped') return STOPPED_BY[str(task.stopped_by)] || 'Stopped';
        if (state === 'lost') return 'Lost at restart';
        if (state === 'checking') return 'Checking after a restart...';
        return 'Ended';
    }

    function taskRow(task, extraSec) {
        var t = isObj(task) ? task : {};
        var cmd = cutCommand(t.command);
        var lines = stripColour(t.last_lines).replace(/\n+$/, '');
        return {
            id: str(t.id),
            command: str(t.command),
            shortCommand: cmd.text,
            cut: cmd.cut,
            description: str(t.description),
            state: str(t.state) || 'exited',
            words: stateWords(t, extraSec),
            running: t.state === 'running',
            canStop: t.state === 'running',
            lines: lines,
            noOutput: !lines.trim(),
            dropWords: dropWords(t.dropped_bytes)
        };
    }

    function todoRow(item) {
        var status = Object.prototype.hasOwnProperty.call(TODO_WORDS, item.status) ? item.status : 'pending';
        return { id: str(item.id), text: str(item.content), status: status, words: TODO_WORDS[status] };
    }

    function readSnapshot(body) {
        if (!isObj(body) || body.ok !== true || !Array.isArray(body.todos) || !Array.isArray(body.tasks)) {
            return { ok: false };
        }
        var todos = body.todos.filter(isObj).map(todoRow);
        var tasks = body.tasks.filter(function (t) {
            return isObj(t) && typeof t.id === 'string' && t.id;
        });
        return { ok: true, todos: todos, tasks: tasks, empty: !todos.length && !tasks.length };
    }

    function summary(snap) {
        if (!snap || !snap.ok) return '';
        var parts = [];
        if (snap.todos.length) {
            var done = snap.todos.filter(function (r) { return r.status === 'completed'; }).length;
            parts.push(done + ' of ' + snap.todos.length + ' to-dos done');
        }
        var running = snap.tasks.filter(function (t) { return t.state === 'running'; }).length;
        var other = snap.tasks.length - running;
        // What is running is the news; ended tasks are counted only when nothing runs.
        if (running) parts.push(running + ' running');
        else if (other) parts.push(other + (other === 1 ? ' task ended' : ' tasks ended'));
        return parts.join(', ');
    }

    function stopWords(result) {
        return STOP_NOTES[str(result)] || '';
    }

    root.WorkPanelModel = {
        readSnapshot: readSnapshot,
        taskRow: taskRow,
        todoRow: todoRow,
        summary: summary,
        stripColour: stripColour,
        stopWords: stopWords,
        durationWords: durationWords,
        CUT: CUT
    };
}(typeof window !== 'undefined' ? window : globalThis));
