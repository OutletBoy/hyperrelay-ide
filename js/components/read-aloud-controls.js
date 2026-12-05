/*
 * readaloud-7 -- the read-aloud transport controls.
 *
 * Play / Pause / Stop in the PF-7 message-actions row, plus the phone sheet's
 * playback items. Everything here RENDERS a playback state that someone else
 * owns: decision 3 says the UI derives from the engine, never from an event,
 * so this module never decides what the read is doing -- it is handed the
 * state and draws it.
 *
 * Extracted from js/components/read-aloud.js in the readaloud-7 slice
 * (sec-9: that file was 772 lines, over the 700 soft ceiling, and this slice
 * touched the cluster). The player attaches its host once at boot.
 *
 * Read-aloud Stop is action id stop_readaloud; MENU_DEFS "Stop generation"
 * keeps stop, and the splice operands below are what keeps the two apart.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-19-readaloud-7-the-read-cannot-survive-a-single-engine-error.md
 */
(function () {
    'use strict';

    var STOP_READALOUD = 'stop_readaloud';
    var ICON_PLAY = '<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="8,5 19,12 8,19"/></svg>';
    var ICON_PAUSE = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>';
    var ICON_STOP = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="1"/></svg>';

    /* copylog: the row carries Play / Pause / Stop only. The speech log's Copy
     * button lives in Settings > Speech (read-aloud-settings-diagnostics.js).
     * Plan: docs/PLANS/done/ide-phone/2026-09-22-copylog-the-speech-log-button-moves-into-settings.md */

    /* host: { playbackState(turn), rowFor(turn), onPause(turn, btn), onStop(turn, btn) } */
    var host = null;

    function attach(next) {
        host = next || null;
    }

    function stateOf(turn) {
        return host && typeof host.playbackState === 'function' ? host.playbackState(turn) : 'idle';
    }

    function rowOf(turn) {
        if (host && typeof host.rowFor === 'function') return host.rowFor(turn);
        return turn && turn.querySelector ? turn.querySelector('.hr-msg-actions') : null;
    }

    function setButtonPlay(btn) {
        if (!btn) return;
        btn.setAttribute('aria-label', 'Play');
        btn.setAttribute('title', 'Play');
        btn.innerHTML = ICON_PLAY;
        if (btn.style) btn.style.display = '';
    }

    function makeControl(action, label, icon, handler, turn) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'hr-msg-action';
        btn.setAttribute('data-action', action);
        btn.setAttribute('aria-label', label);
        btn.setAttribute('title', label);
        btn.innerHTML = icon;
        btn.addEventListener('click', function (event) {
            if (event && event.stopPropagation) event.stopPropagation();
            handler(turn, btn);
        });
        return btn;
    }

    function insertAfter(node, next) {
        if (!node || !node.parentNode || !next) return;
        var parent = node.parentNode;
        var sib = node.nextSibling;
        if (sib) parent.insertBefore(next, sib);
        else parent.appendChild(next);
    }

    function pauseHandler(turn, btn) {
        if (host && typeof host.onPause === 'function') host.onPause(turn, btn);
    }

    function stopHandler(turn, btn) {
        if (host && typeof host.onStop === 'function') host.onStop(turn, btn);
    }

    function syncCluster(turn) {
        if (!turn || !turn.querySelector) return;
        var row = rowOf(turn);
        if (!row) return;
        var play = row.querySelector('[data-action="play"]');
        var pause = row.querySelector('[data-action="pause"]');
        var stop = row.querySelector('[data-action="' + STOP_READALOUD + '"]');
        var state = stateOf(turn);
        if (state === 'idle') {
            if (play && !play.disabled && !play.getAttribute('disabled')) setButtonPlay(play);
            if (pause && pause.remove) pause.remove();
            if (stop && stop.remove) stop.remove();
            return;
        }
        if (state === 'speaking') {
            if (play && play.style) play.style.display = 'none';
            if (!pause && play) {
                pause = makeControl('pause', 'Pause', ICON_PAUSE, pauseHandler, turn);
                insertAfter(play, pause);
            }
            var after = row.querySelector('[data-action="pause"]') || play;
            if (!stop && after) {
                stop = makeControl(STOP_READALOUD, 'Stop', ICON_STOP, stopHandler, turn);
                insertAfter(after, stop);
            }
            return;
        }
        if (play) setButtonPlay(play);
        if (pause && pause.remove) pause.remove();
        if (!stop && play) {
            stop = makeControl(STOP_READALOUD, 'Stop', ICON_STOP, stopHandler, turn);
            insertAfter(play, stop);
        }
    }

    function sheetPlaybackItems(turn) {
        var state = stateOf(turn);
        if (state === 'speaking') {
            return [
                { action: 'pause', label: 'Pause', tone: null },
                { action: STOP_READALOUD, label: 'Stop', tone: null }
            ];
        }
        if (state === 'paused') {
            return [
                { action: 'play', label: 'Play', tone: null },
                { action: STOP_READALOUD, label: 'Stop', tone: null }
            ];
        }
        return [{ action: 'play', label: 'Play', tone: null }];
    }

    function adjustSheetItems(items, turn) {
        var out = [];
        var spliced = false;
        for (var i = 0; i < (items || []).length; i++) {
            var action = items[i] && items[i].action;
            if (action === 'play' || action === 'pause' || action === STOP_READALOUD) {
                if (!spliced) {
                    var extra = sheetPlaybackItems(turn);
                    for (var j = 0; j < extra.length; j++) out.push(extra[j]);
                    spliced = true;
                }
                continue;
            }
            out.push(items[i]);
        }
        return out;
    }

    function wrapSurfaces() {
        if (!window.MessageActions || wrapSurfaces.done) return;
        wrapSurfaces.done = true;
        var origMount = window.MessageActions.mountTurn;
        if (typeof origMount === 'function') {
            window.MessageActions.mountTurn = function (turn) {
                origMount.apply(this, arguments);
                syncCluster(turn);
            };
        }
        var origSheet = window.MessageActions.sheetItemsFor;
        if (typeof origSheet === 'function') {
            window.MessageActions.sheetItemsFor = function (turn, chat) {
                return adjustSheetItems(origSheet(turn, chat), turn);
            };
        }
    }

    window.ReadAloudControls = {
        STOP_ACTION: STOP_READALOUD,
        ICON_PLAY: ICON_PLAY,
        ICON_PAUSE: ICON_PAUSE,
        ICON_STOP: ICON_STOP,
        attach: attach,
        setButtonPlay: setButtonPlay,
        makeControl: makeControl,
        insertAfter: insertAfter,
        syncCluster: syncCluster,
        sheetPlaybackItems: sheetPlaybackItems,
        adjustSheetItems: adjustSheetItems,
        wrapSurfaces: wrapSurfaces
    };
})();
