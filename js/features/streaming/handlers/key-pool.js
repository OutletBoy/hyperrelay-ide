/**
 * key-pool.js -- keypool-c2a. The page side of one reply carried across the
 * keys of a key pool: the waiting line, the key-change note, the seam, the
 * dropped attempt and the keys-paused card.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2-the-page-draws-the-pool.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/key-pool-card.md
 *
 * WHAT IS SAVED. Only the card: the server saves it as the reply's last part
 * (type "key_pool_paused") and renderer.js draws it from history through the
 * same component (js/components/key-pool-card.js). The waiting line, the note,
 * the seam and the dropped-attempt line are live only; at the stream's end the
 * saved reply (one message) replaces them.
 *
 * THE ROLLBACK. A model call starts at the stream's start, after each tool
 * result and after each stream_continued; checkpoint() records what the reply
 * holds then (the content nodes and the lengths of fullText / rawFullText).
 * attempt_dropped with shown=true puts the reply back to the last checkpoint
 * -- what that attempt streamed (text, reasoning, tool cards) leaves; what an
 * earlier key kept stays -- and the renderer keeps streaming (it is flushed
 * and resumed, never destroyed). The key-pool lines themselves always stay.
 *
 * TEARDOWN. teardown() runs on every way a stream ends (stream-controller's
 * finally: end, abort, error); the waiting line's timer also stops itself the
 * moment its line has left the page (a chat switch, a history redraw).
 *
 * Live words come from the event and are set with textContent only.
 *
 * SLOW START (slowwait). provider_waiting -- the provider has not started this
 * reply yet, on any send, pool or not -- draws the same waiting line (same
 * element, same look) reading "Waiting for <Provider> to start — 40 s", the
 * count going up from the event's waited_s; the first word, an error, the end
 * or a Stop clears it. data-wait-kind on the line says which wait it is.
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-slowwait-a-slow-start-is-shown-and-stop-works.md
 *
 * CONTINUE (keypool-c2b). The live card records the agent and the model the
 * paused send used, and the entry id once turn_saved names it (the same id the
 * saved entry has: the server's turn_saved msg_id is the entry it wrote);
 * js/features/streaming/continue-reply.js sends the Continue.
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2b-continue-on-the-card.md
 *
 * THE RELAY HOP (keypool-c2c). The hop's bubble has no streaming renderer; it
 * writes through textSegments() below, so its text keeps its order across a
 * seam and its rollback takes only the dropped attempt's text.
 */

const LINE_ATTR = 'data-keypool-line';
const WAIT_TICK_MS = 1000;

const GLYPHS = {
    rotated: 'fa-key',
    dropped: 'fa-rotate-left',
};

function dismissTyping(state) {
    if (!state.typingIndicatorDismissed && window.ScrollManager) {
        window.ScrollManager.hideTypingIndicator();
        state.typingIndicatorDismissed = true;
    }
}

function contentAdded() {
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

function isElement(node) {
    return !!node && node.nodeType === 1;
}

function isLine(node) {
    return isElement(node) && node.hasAttribute(LINE_ATTR);
}

/** A renderer segment nothing was written into yet (the next text lands there). */
function isEmptySegment(node) {
    return isElement(node) && node.classList.contains('sr-segment') && node.childNodes.length === 0;
}

function isWave(node) {
    return isElement(node) && node.classList.contains('streaming-meta');
}

/** The last node of the reply a person can see, skipping the wave and empty segments. */
function lastVisible(host) {
    let node = host.lastChild;
    while (node && (isEmptySegment(node) || isWave(node) || (node.nodeType === 3 && !node.textContent.trim()))) {
        node = node.previousSibling;
    }
    return node;
}

/** Append a block the way every handler does: seal the text segment, add, start a new one. */
function insertBlock(state, el) {
    const host = state.contentDiv;
    if (!host) return;
    const r = state.streamRenderer;
    if (r) r.flush();
    host.appendChild(el);
    if (r) r.resume();
    contentAdded();
}

function makeLine(kind, words, title) {
    const el = document.createElement('div');
    el.className = 'kpc-line kpc-line--' + kind;
    el.setAttribute(LINE_ATTR, kind);
    if (title) el.setAttribute('title', title);
    const glyph = document.createElement('i');
    glyph.className = 'fa-solid ' + GLYPHS[kind] + ' kpc-line-glyph';
    glyph.setAttribute('aria-hidden', 'true');
    const span = document.createElement('span');
    span.className = 'kpc-line-text';
    span.textContent = words;
    el.appendChild(glyph);
    el.appendChild(span);
    return el;
}

function makeSeam(words) {
    const el = document.createElement('div');
    el.className = 'kpc-seam';
    el.setAttribute(LINE_ATTR, 'seam');
    el.setAttribute('role', 'separator');
    el.setAttribute('aria-label', words);
    el.setAttribute('title', words);
    const label = document.createElement('span');
    label.className = 'kpc-seam-label';
    label.textContent = 'continued';
    el.appendChild(label);
    return el;
}

// ---------------------------------------------------------------- checkpoint

/**
 * Record where the model call that starts now begins. The renderer's open
 * segment is sealed first, so the text written so far is a kept node and the
 * next text lands in a fresh segment.
 */
function checkpoint(state) {
    const host = state.contentDiv;
    if (!host) {
        state.keyPoolCheckpoint = null;
        return;
    }
    // With no text yet, nothing can sit unrendered in the open segment: the
    // DOM is left exactly as it is (an ordinary reply's start is untouched).
    const r = (state.fullText || '').length ? state.streamRenderer : null;
    if (r) r.flush();
    state.keyPoolCheckpoint = {
        host,
        nodes: Array.from(host.childNodes).filter((n) => !isEmptySegment(n) && !isWave(n)),
        fullText: (state.fullText || '').length,
        rawFullText: (state.rawFullText || '').length,
    };
    if (r) r.resume();
}

function rollback(state) {
    const host = state.contentDiv;
    if (!host) return;
    let cp = state.keyPoolCheckpoint;
    // A handoff moved the reply to a new bubble after the checkpoint: the
    // model call began at that bubble's start (handoff.js resets fullText).
    if (!cp || cp.host !== host) cp = { host, nodes: [], fullText: 0, rawFullText: 0 };
    const r = state.streamRenderer;
    if (r) r.flush();
    const keep = new Set(cp.nodes);
    for (const node of Array.from(host.childNodes)) {
        if (keep.has(node) || isLine(node) || isWave(node)) continue;
        host.removeChild(node);
    }
    if (state.currentThoughtDiv && !host.contains(state.currentThoughtDiv)) {
        if (state.currentThoughtRenderer) {
            try { state.currentThoughtRenderer.destroy(); } catch (_e) { /* non-fatal */ }
        }
        state.currentThoughtDiv = null;
        state.currentThoughtRenderer = null;
    }
    const tools = state.activeTools || {};
    for (const id of Object.keys(tools)) {
        const t = tools[id];
        if (t && t.card && !host.contains(t.card)) delete tools[id];
    }
    // The renderer's own _fullBuffer is NOT cut back: nothing may read
    // getFullText() for the saved text (the server's parts are the record).
    state.fullText = (state.fullText || '').slice(0, cp.fullText);
    state.rawFullText = (state.rawFullText || '').slice(0, cp.rawFullText);
    if (r) r.resume();
}

// ---------------------------------------------------------------- waiting line

function waitPhrase(w) {
    if (w.deadline === null) return 'next try soon';
    const left = Math.ceil((w.deadline - Date.now()) / 1000);
    if (left <= 0) return 'trying now';
    if (left < 90) return 'next try in ' + left + ' s';
    return 'next try in ' + Math.ceil(left / 60) + ' min';
}

/** "40 s", "2 min 05 s": how long the provider has been silent, never less than the server said. */
function waitedPhrase(w) {
    const since = Math.max(0, Date.now() - w.receivedAt);   // a clock set back never counts down
    const total = Math.floor(w.waited + since / 1000);
    if (total < 60) return total + ' s';
    const sec = total % 60;
    return Math.floor(total / 60) + ' min ' + (sec < 10 ? '0' : '') + sec + ' s';
}

function paintWaiting(w) {
    w.count.textContent = ' — ' + (w.kind === 'provider' ? waitedPhrase(w) : waitPhrase(w));
}

function setText(el, value) {
    if (el.textContent !== value) el.textContent = value;
}

function restoreStop(button) {
    button.disabled = false;
    button.textContent = 'Stop';
}

/** A Stop whose request failed (it threw, rejected, or answered not ok) is a live Stop again. */
function stopTheReply(button) {
    button.disabled = true;
    button.textContent = 'Stopping…';
    if (typeof window.stopGeneration === 'function') {
        let ack;
        try { ack = window.stopGeneration(); } catch (_e) { restoreStop(button); return; }
        Promise.resolve(ack).then((r) => {
            if (r === false || (r && typeof r === 'object' && r.ok === false)) restoreStop(button);
        }, () => restoreStop(button));
        return;
    }
    const stop = document.getElementById('stop-btn');
    if (stop) stop.click();
}

function buildWaiting() {
    const el = document.createElement('div');
    el.className = 'kpc-wait';
    el.setAttribute(LINE_ATTR, 'waiting');
    const status = document.createElement('span');
    status.className = 'kpc-wait-status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const glyph = document.createElement('i');
    glyph.className = 'fa-solid fa-hourglass-half kpc-line-glyph';
    glyph.setAttribute('aria-hidden', 'true');
    const words = document.createElement('span');
    words.className = 'kpc-wait-text';
    words.textContent = 'Waiting for a key';
    // The count changes every second: kept out of the live region so a
    // screen reader hears "Waiting for a key" once, not a tick a second.
    const count = document.createElement('span');
    count.className = 'kpc-wait-count';
    count.setAttribute('aria-hidden', 'true');
    // The event's sentence, said once per key_waiting (visually hidden; the
    // title carries it for the eye).
    const said = document.createElement('span');
    said.className = 'kpc-sr-only';
    status.appendChild(glyph);
    status.appendChild(words);
    status.appendChild(count);
    status.appendChild(said);
    const stop = document.createElement('button');
    stop.type = 'button';
    stop.className = 'kpc-wait-stop';
    stop.setAttribute('data-keypool-stop', '');
    stop.textContent = 'Stop';
    stop.addEventListener('click', () => stopTheReply(stop));
    el.appendChild(status);
    el.appendChild(stop);
    return { el, words, count, said, stop, kind: 'key', deadline: null, waited: 0, receivedAt: 0, timer: null };
}

function removeWaiting(state) {
    const w = state.keyPoolWaiting;
    if (!w) return;
    if (w.timer) clearInterval(w.timer);
    w.timer = null;
    if (w.el.parentNode) w.el.parentNode.removeChild(w.el);
    state.keyPoolWaiting = null;
}

/** The reply's one waiting line, made on the first wait, kept for the next; set to `kind`. */
function waitingLine(state, kind) {
    const host = state.contentDiv;
    if (!host) return null;
    dismissTyping(state);
    let w = state.keyPoolWaiting;
    if (w && !host.contains(w.el)) {
        removeWaiting(state);
        w = null;
    }
    if (!w) {
        w = buildWaiting();
        state.keyPoolWaiting = w;
        host.appendChild(w.el);
        contentAdded();
    }
    w.kind = kind;
    w.el.setAttribute('data-wait-kind', kind);
    return w;
}

function titleFrom(w, message) {
    if (message) w.el.setAttribute('title', message);
    else w.el.removeAttribute('title');
}

function showWaiting(state, ev) {
    const w = waitingLine(state, 'key');
    if (!w) return;
    titleFrom(w, ev.message);
    setText(w.words, 'Waiting for a key');
    w.said.textContent = ev.message || '';
    // A wait that goes on means the Stop did not take: it is a live Stop again.
    if (w.stop.disabled) restoreStop(w.stop);
    w.deadline = ev.next_try_s === null ? null : Date.now() + ev.next_try_s * 1000;
    startTicking(state, w);
}

/**
 * onProviderWaiting({provider_label, waited_s, message}): the provider has not
 * started yet. The sentence is set only when it changes (one hearing, not one a
 * tick); a pressed Stop stays pressed -- the server sends one more notice to wake
 * its pump after a Stop, and a failed Stop request restores the button itself.
 */
function showProviderWaiting(state, ev) {
    const e = ev || {};
    const w = waitingLine(state, 'provider');
    if (!w) return;
    titleFrom(w, e.message);
    setText(w.words, 'Waiting for ' + (e.provider_label || 'the model') + ' to start');
    setText(w.said, e.message || '');
    w.waited = typeof e.waited_s === 'number' && e.waited_s > 0 ? e.waited_s : 0;
    w.receivedAt = Date.now();
    startTicking(state, w);
}

function startTicking(state, w) {
    paintWaiting(w);
    if (w.timer) clearInterval(w.timer);
    w.timer = setInterval(() => {
        if (!w.el.isConnected) {
            clearInterval(w.timer);
            w.timer = null;
            if (state.keyPoolWaiting === w) state.keyPoolWaiting = null;
            return;
        }
        paintWaiting(w);
    }, WAIT_TICK_MS);
}

// ---------------------------------------------------------------- the events

function showCard(state, ev) {
    const host = state.contentDiv;
    if (!host || !window.KeyPoolCard) return;
    dismissTyping(state);
    // One card per reply: a reply that pauses again shows only the new card.
    host.querySelectorAll('[data-key-pool-card]').forEach((c) => c.parentNode.removeChild(c));
    insertBlock(state, window.KeyPoolCard.build(ev, { agentId: cardAgent(state), model: cardModel(state) }));
}

/**
 * The send's model, recorded for the agent it was sent to (stream-controller.js,
 * continue-reply.js). A card carries it only while that agent is the one that
 * paused: after a handoff the model was another agent's, and none is sent.
 */
function recordModel(state, agentId, model) {
    state.keyPoolModel = model || null;
    state.keyPoolModelAgent = model ? agentId : null;
}

function cardModel(state) {
    if (!state.keyPoolModel || !state.keyPoolModelAgent) return null;
    return state.keyPoolModelAgent === state.activeAgentId ? state.keyPoolModel : null;
}

/**
 * The agent that wrote the paused reply, as its saved entry names it
 * (`agent_id`): the active bubble's configured id (a handoff records it there;
 * activeAgentId may hold the slug), else the active agent.
 */
function cardAgent(state) {
    const meta = Array.isArray(state.bubbles) ? state.bubbles.find((b) => b && b.bubbleId === state.activeBubbleId) : null;
    return (meta && meta.agentId) || state.activeAgentId;
}

/** turn_saved names the entry the reply was saved as: the live card can be continued. */
function onTurnSaved(state, ev) {
    const id = ev && typeof ev.msg_id === 'string' ? ev.msg_id : '';
    const host = state.contentDiv;
    if (!id || !host) return;
    host.querySelectorAll('[data-key-pool-card]').forEach((c) => c.setAttribute('data-entry-id', id));
}

function rotatedWords(ev) {
    if (ev.message) return ev.message;
    return ev.to_key ? 'This reply goes on with ' + ev.to_key + '.' : 'This reply goes on with another key.';
}

/** onKeyPool(type, payload): key_waiting / key_rotated / pool_paused. */
function onKeyPool(state, type, ev) {
    const e = ev || {};
    if (type === 'key_waiting') showWaiting(state, e);
    else if (type === 'key_rotated') insertBlock(state, makeLine('rotated', rotatedWords(e)));
    else if (type === 'pool_paused') showCard(state, e);
}

/** onAttemptDropped({attempt, shown, message}). */
function onAttemptDropped(state, ev) {
    const e = ev || {};
    if (!e.shown || !state.contentDiv) return;
    rollback(state);
    const words = e.message || 'The reply is starting again.';
    const last = lastVisible(state.contentDiv);
    // Two drops in a row with the same words read as one line.
    if (isLine(last) && last.getAttribute(LINE_ATTR) === 'dropped' && last.textContent === words) return;
    insertBlock(state, makeLine('dropped', words));
}

/** Reasoning shown after the last kept text was cut part-way: it leaves, as on reload. */
function dropTrailingThoughts(host) {
    let node = host.lastChild;
    while (node) {
        const prev = node.previousSibling;
        if (isElement(node) && (node.matches('details.thought-accordion') || node.matches('.content-part-thought'))) {
            host.removeChild(node);
        } else if (!(isEmptySegment(node) || isWave(node) || isLine(node) ||
                     (node.nodeType === 3 && !node.textContent.trim()))) {
            break;
        }
        node = prev;
    }
}

/** onStreamContinued({attempt, kept_chars, dropped_thinking, message}). */
function onStreamContinued(state, ev) {
    const e = ev || {};
    const host = state.contentDiv;
    if (!host) return;
    if (e.dropped_thinking) dropTrailingThoughts(host);
    const words = e.message || 'Another key carries the reply on from where it was cut.';
    const last = lastVisible(host);
    // Two seams with nothing between them mark the same point: one marker.
    if (isLine(last) && last.getAttribute(LINE_ATTR) === 'seam') {
        last.setAttribute('title', words);
        last.setAttribute('aria-label', words);
    } else {
        insertBlock(state, makeSeam(words));
    }
    checkpoint(state);
}

// ---------------------------------------------------------------- plain-text segments (the relay hop)

/**
 * keypool-c2c. The text writer of a reply with no streaming renderer (the relay
 * hop, relay-orchestrator.js), set as state.streamRenderer: it keeps the
 * renderer's contract with the handlers above -- flush() seals the open
 * segment, resume() lets the next text open a new one -- so insertBlock,
 * checkpoint and rollback work on it unchanged. Text goes into the open
 * segment only while that segment is the last thing in the reply a person can
 * see; after a seam, a key-pool line, a card or a thought it opens a new
 * segment after it. Each chunk is added to state.fullText / rawFullText (what
 * checkpoint and rollback measure). Words are text nodes (a newline is a
 * <br>), never parsed as markup.
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-c2c-the-relay-hop-keeps-order.md
 */
function textSegments(state, className) {
    let open = null;
    function write(chunk) {
        const host = state.contentDiv;
        if (!host || typeof chunk !== 'string' || !chunk) return;
        // Sealed, rolled back, or something drawn after it: a new segment at the end.
        if (!open || lastVisible(host) !== open) {
            open = document.createElement('div');
            open.className = className;
            host.appendChild(open);
        }
        chunk.split('\n').forEach((part, i) => {
            if (i) open.appendChild(document.createElement('br'));
            if (part) open.appendChild(document.createTextNode(part));
        });
        state.fullText = (state.fullText || '') + chunk;
        state.rawFullText = (state.rawFullText || '') + chunk;
    }
    return { write, flush() { open = null; }, resume() {} };
}

/** The stream callbacks, bound to one stream's state. */
function callbacks(state) {
    return {
        onKeyPool: (type, ev) => onKeyPool(state, type, ev),
        onAttemptDropped: (ev) => onAttemptDropped(state, ev),
        onStreamContinued: (ev) => onStreamContinued(state, ev),
        onProviderWaiting: (ev) => showProviderWaiting(state, ev),
        onTurnSaved: (ev) => onTurnSaved(state, ev),
    };
}

/**
 * Wrap a stream's callback surface so any event of the reply other than a
 * key_waiting or a provider_waiting removes the waiting line first (text, a
 * rotation, a pause, a tool, the end, an error).
 */
function clearWaitingOnEvents(state, surface) {
    const out = {};
    Object.keys(surface).forEach((name) => {
        const fn = surface[name];
        if (typeof fn !== 'function') {
            out[name] = fn;
            return;
        }
        out[name] = function (...args) {
            const waits = (name === 'onKeyPool' && args[0] === 'key_waiting') || name === 'onProviderWaiting';
            if (!waits) removeWaiting(state);
            return fn.apply(this, args);
        };
    });
    return out;
}

/** Every way a stream ends: the waiting line and its timer go. */
function teardown(state) {
    removeWaiting(state);
    state.keyPoolCheckpoint = null;
}

export const keyPoolHandlers = {
    checkpoint,
    callbacks,
    clearWaitingOnEvents,
    teardown,
    onKeyPool,
    onAttemptDropped,
    onStreamContinued,
    onProviderWaiting: showProviderWaiting,
    onTurnSaved,
    recordModel,
    textSegments,
};
