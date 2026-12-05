/**
 * stop-controller.js -- the page's one Stop (stopall-b).
 *
 * One registry of what this page has running in each chat -- the Rebuild fetch, a Continue, a
 * handoff hop, a relay step, and the timers that would start the next one -- and one stopAll(chat)
 * that ends all of it at once:
 *   1. every local fetch of the chat is aborted in the same tick (text stops drawing now);
 *   2. every pending start of the chat (a hop, a queued relay step) is cancelled and the chat's
 *      generation moves on, so a start that fires late finds itself stale and does not run;
 *   3. the server is told now, by chat id plus this page's own stream ids when it has them -- so a
 *      phone, a second tab or a reloaded page stops the answer just as the page that started it;
 *      the outside streams (Heartbeat, an outside agent session) are stopped by their own routes;
 *   4. the bubble says "Stopped" and the Stop button shows it was pressed, at once.
 * After a Stop the chat is "ended by Stop" until the next answer starts there. A flow that begins
 * before a Stop (auto-pilot, a relay hand-off, the steer follow-up) carries its stamp() to the work
 * it starts, and refused(stamp) turns that work away for good -- even after the next answer.
 * Every request that starts AI work goes through one door, aiFetch(url, init, { cause }) (stopall-e):
 * it refuses a stopped flow's request, and tracks the rest so Stop reaches them and shows while they run.
 *
 * The callers (chat-pane.js stopGeneration, the Rebuild stream client, relay-orchestrator.js,
 * chat-steer.js, auto-pilot.js, app.js) only call in here.
 * Guide: docs/Master-Project-Guide/rebuild/frontend/stop-controller.md
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-b-stop-works-from-any-page.md
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md
 */

export const REBUILD_CHAT = '/api/engine-rebuild/chat';
/**
 * The routes that start AI work (and /api/send, the first step of a flow that then asks the AI).
 * aiFetch is the one door to them; tests/test_stopall_ui.js's census fails when a file in js/ calls
 * one of these any other way.
 */
export const AI_ROUTES = Object.freeze([REBUILD_CHAT, '/api/send']);
// oneengine-a: the old engine's send routes left this list with the old engine; the server refuses
// them (server/routes/one_engine.py) and tests/test_oneengine_ui.js fails if a page script names one.

export const REBUILD_STOP = '/api/engine-rebuild/stop';
export const STABLE_STOP = '/api/agent/v1/stop';
export const HEARTBEAT_STOP = '/api/heartbeat/stop';

export const WORDS = Object.freeze({
    stopped: 'Stopped',
    outside: 'Stopped here. The outside tool may still finish.',
    retrying: 'Could not reach the server to stop it. Trying once more.',
    failed: 'Could not reach the server to stop it, so the answer may still finish there. Press Stop to try again.',
    pressed: 'Stopping',
});

/** The wait before the one retry of a stop POST that did not get through. */
export const RETRY_MS = 1500;
/** A stop POST with no answer by then counts as not reached (a hung server must not block the next Stop). */
export const STOP_TIMEOUT_MS = 5000;
/** The longest a new send waits for a stop POST in flight, so the server hears the Stop first. */
export const SEND_WAIT_MAX_MS = 2000;

const DEFAULT_CHAT = 'default.json';
export const BUTTON_LABEL = 'Stop generation';   // the composer Stop's label; the card Stop reads it (tool-live-output.js)
const MARK_CLASS = 'chat-stopped-mark';
// What a live answer looks like in the history: a Rebuild turn's rail, a hop bubble, a legacy relay bubble.
const LIVE = '.chat-rail[data-streaming="true"], [data-live-stream], .streaming-indicator:not(.hidden)';
const TURN = '.chat-turn, .ai-message';
// The ids a stream sent that the server's stop route resolves (stream_request_parser._resolve_session_id).
const STOP_IDS = ['session_id', 'agent_id'];
// How many stopped answers per chat the sweep remembers (the newest are the ones it could meet).
const HELD_ANSWERS_MAX = 64;

/** What a refused door call resolves to: not ok, and isStop() knows it (its name is AbortError). */
function stoppedResult() {
    return Object.freeze({ ok: false, status: 0, stopped: true, name: 'AbortError', body: null,
                           json: async () => ({}), text: async () => '' });
}

/**
 * *res* with a body that calls *done* when it ends, fails or is cancelled (a streamed answer stays
 * tracked until then). Where the body cannot be watched, it stays tracked until its controller is
 * aborted -- every streaming caller aborts its own when it is finished.
 */
function watchBody(res, done) {
    if (!res || !res.ok) { done(); return res; }
    if (!res.body || typeof res.body.getReader !== 'function'
        || typeof ReadableStream !== 'function' || typeof Response !== 'function') return res;
    const reader = res.body.getReader();
    const body = new ReadableStream({
        pull: (c) => reader.read().then(({ done: end, value }) => {
            if (end) { done(); c.close(); } else c.enqueue(value);
        }, (err) => { done(); c.error(err); }),
        cancel: (why) => { done(); return reader.cancel(why); },
    });
    return new Response(body, { status: res.status, statusText: res.statusText, headers: res.headers });
}

/**
 * The signal a door call sends: the door's own (Stop aborts it) joined with the caller's init.signal,
 * so the caller's abort still ends the request. AbortSignal.any where the page has it; otherwise the
 * caller's abort is forwarded to the door's controller (unhook() drops that listener when the call is
 * over). The caller's own controller is never aborted by a Stop.
 */
function withCallerSignal(controller, own) {
    const none = { signal: controller.signal, unhook() {} };
    if (!own || own === controller.signal) return none;
    if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.any === 'function') {
        return { signal: AbortSignal.any([controller.signal, own]), unhook() {} };
    }
    const forward = () => { try { controller.abort(own.reason); } catch (_) { /* already ended */ } };
    if (own.aborted) { forward(); return none; }
    own.addEventListener('abort', forward, { once: true });
    return { signal: controller.signal, unhook: () => own.removeEventListener('abort', forward) };
}

/** The page and clock the controller works on (tests pass their own). */
function makeEnv(env) {
    const win = () => env.window || (typeof window !== 'undefined' ? window : globalThis);
    return {
        win,
        doc: () => env.document || win().document || (typeof document !== 'undefined' ? document : null),
        startTimer: (fn, ms) => (env.setTimeout ? env.setTimeout(fn, ms) : setTimeout(fn, ms)),
        clearTimer: (id) => (env.clearTimeout ? env.clearTimeout(id) : clearTimeout(id)),
        fetch: (url, init) => (env.fetch ? env.fetch(url, init) : fetch(url, init)),
    };
}

/** What the person sees at once: the pressed Stop button and the "Stopped" mark on each live bubble. */
function createStopMarks(e) {
    function stopButton() {
        const d = e.doc();
        return d && typeof d.getElementById === 'function' ? d.getElementById('stop-btn') : null;
    }

    function pressButton() {
        const b = stopButton();
        if (!b || b.classList.contains('hidden')) return;
        b.disabled = true;
        b.setAttribute('aria-busy', 'true');
        b.setAttribute('data-stopping', 'true');
        b.setAttribute('aria-label', WORDS.pressed);
        b.title = WORDS.pressed;
    }

    function releaseButton() {
        const b = stopButton();
        if (!b || !b.hasAttribute('data-stopping')) return;
        b.disabled = false;
        b.removeAttribute('aria-busy');
        b.removeAttribute('data-stopping');
        b.setAttribute('aria-label', BUTTON_LABEL);
        b.title = BUTTON_LABEL;
    }

    function markTurn(d, turn, label) {
        turn.querySelectorAll('.chat-rail[data-streaming="true"]').forEach((r) => r.setAttribute('data-streaming', 'false'));
        turn.querySelectorAll('.streaming-indicator').forEach((el) => el.classList.add('hidden'));
        turn.querySelectorAll('.animate-spin, .animate-pulse').forEach((el) => el.classList.remove('animate-spin', 'animate-pulse'));
        turn.setAttribute('data-stopped', 'true');
        if (turn.querySelector('.' + MARK_CLASS)) return;
        const mark = d.createElement('div');
        mark.className = MARK_CLASS;
        mark.setAttribute('role', 'status');
        mark.textContent = label;
        (turn.querySelector('.chat-body') || turn).appendChild(mark);
    }

    /** Every live bubble says Stopped now (the outside one with no stop route says so). */
    function markBubbles(outside) {
        const d = e.doc();
        const history = d && typeof d.getElementById === 'function' ? d.getElementById('chat-history') : null;
        if (!history) return;
        const turns = new Set();
        history.querySelectorAll(LIVE).forEach((el) => turns.add(el.closest(TURN) || el));
        turns.forEach((turn) => {
            const unrouted = outside && !outside.routed && outside.bubble && turn.id === outside.bubble;
            markTurn(d, turn, unrouted ? WORDS.outside : WORDS.stopped);
        });
    }

    return { pressButton, releaseButton, markBubbles };
}

/** Telling the server: the timed POST, the one retry with its notices, one stop POST in flight. */
function createStopPost(e, marks) {
    let chain = null;            // the last stop POST asked for: { key, waiting, done }

    function notice(text) {
        const w = e.win();
        if (w.ChatSync && typeof w.ChatSync.showNotice === 'function') w.ChatSync.showNotice(text);
        else if (text && typeof w.showToast === 'function') w.showToast(text, 'warning');
    }

    function request(url, body) {
        return new Promise((resolve, reject) => {
            const ctl = typeof AbortController === 'function' ? new AbortController() : null;
            const timer = e.startTimer(() => {
                reject(new Error('stop not answered'));
                if (ctl) ctl.abort();
            }, STOP_TIMEOUT_MS);
            const done = (fn) => (v) => { e.clearTimer(timer); fn(v); };
            const init = { method: 'POST', headers: { 'Content-Type': 'application/json' },
                           body: JSON.stringify(body), keepalive: true, signal: ctl ? ctl.signal : undefined };
            new Promise((ok) => ok(e.fetch(url, init))).then(
                done((r) => (r && r.ok ? resolve(r) : reject(new Error('stop refused: ' + (r && r.status))))),
                done(reject));
        });
    }

    function wait(ms) { return new Promise((resolve) => e.startTimer(resolve, ms)); }

    /** POST the Rebuild stop; one retry; never rejects -- resolves { ok }. */
    function attempt(body) {
        return request(REBUILD_STOP, body).then(() => ({ ok: true }), () => {
            notice(WORDS.retrying);
            return wait(RETRY_MS).then(() => request(REBUILD_STOP, body)).then(
                () => { notice(''); return { ok: true }; },
                () => { notice(WORDS.failed); marks.releaseButton(); return { ok: false }; });
        });
    }

    /**
     * Ask the server to stop. One POST in flight at a time: a second Stop waits for the first, and
     * more presses of the same Stop while one waits join it.
     */
    function postStop(body) {
        if (!body) return Promise.resolve({ ok: true });
        const key = JSON.stringify(body);
        if (chain && chain.waiting && chain.key === key) return chain.done;
        const before = chain;
        const mine = { key, waiting: !!before };
        const go = () => { mine.waiting = false; return attempt(body); };
        mine.done = (before ? before.done.then(go) : go()).then((r) => {
            if (chain === mine) chain = null;
            return r;
        });
        chain = mine;
        return mine.done;
    }

    /** null when no stop POST is in flight; else a promise that settles with it (at most SEND_WAIT_MAX_MS). */
    function stopSettled() {
        if (!chain) return null;
        const pending = chain.done;
        return new Promise((resolve) => {
            const id = e.startTimer(resolve, SEND_WAIT_MAX_MS);
            pending.then(() => { e.clearTimer(id); resolve(); });
        });
    }

    return { request, postStop, stopSettled };
}

/** The work the Rebuild stop route does not reach: the Heartbeat runtime and an agent-engine session. */
function createOutsideStops(request) {
    const agentId = (w) => String(w.activeAgentId || '').trim();
    const sessionId = (w) => String(w.activeAgenticSessionId || '').trim();

    /** The stream another window or the Heartbeat runtime is sending into this page, if one is live. */
    function outsideStream(w) {
        const ext = w._externalStreamHandler;
        if (!ext || typeof ext.isActive !== 'function' || !ext.isActive()) return null;
        const source = String((typeof ext.source === 'function' && ext.source()) || '');
        const heartbeat = source.startsWith('heartbeat');
        return { heartbeat, routed: heartbeat ? !!agentId(w) : !!sessionId(w),
                 bubble: typeof ext.bubble === 'function' ? ext.bubble() : null };
    }

    function stopElsewhere(w, chat, outside) {
        const heartbeat = String(w.interactionMode || '').trim() === 'heartbeat' || !!(outside && outside.heartbeat);
        if (heartbeat && agentId(w)) {
            request(HEARTBEAT_STOP, { agent_id: agentId(w), chat_file: chat }).then(() => {
                const hb = w.HeartbeatModeController;
                if (hb && typeof hb.syncCurrentChat === 'function') hb.syncCurrentChat();
            }, (err) => console.warn('[Stop] the Heartbeat stop did not get through:', err));
        }
        // oneengine-a: a page stream is always the new engine's (stopped by REBUILD_STOP); only an
        // outside agent stream still reported by the server is stopped by its session here.
        const agentStream = !!outside && !outside.heartbeat;
        if (agentStream && sessionId(w)) {
            request(STABLE_STOP, { session_id: sessionId(w) })
                .catch((err) => console.warn('[Stop] the agent stop did not get through:', err));
        }
    }

    return { outsideStream, stopElsewhere };
}

export function createStopController(env = {}) {
    const e = makeEnv(env);
    const marks = createStopMarks(e);
    const post = createStopPost(e, marks);
    const outsideStops = createOutsideStops(post.request);

    const gens = new Map();      // chat -> generation (moves on at every Stop of that chat)
    const live = new Map();      // AbortController -> { chat, ids, turn, action }
    const timers = new Map();    // timer id -> { chat, settle }
    const hooks = [];
    const busyHooks = [];
    const stopped = new Set();   // chats whose answer was ended by Stop, until the next one starts
    const heldAnswers = new Map();   // chat -> ids of answers ended by Stop (the sweep never runs their cards)

    const currentChat = () => String(e.win().currentChat || DEFAULT_CHAT);
    const generation = (chat = currentChat()) => gens.get(chat) || 0;
    const stamp = (chat = currentChat()) => ({ chat, gen: generation(chat) });
    /** The stamp of a flow the person's own click starts: the latch does not hold it; a later Stop does. */
    const stampClick = (chat = currentChat()) => Object.assign(stamp(chat), { person: true });
    const isCurrent = (s) => !s || generation(s.chat) === s.gen;
    /**
     * The one check for work a flow CAUSES (a send, a relay step, a retry, a follow-up): the flow takes
     * stamp() when it begins and carries it to the work; the work is refused when the chat was stopped
     * since, or is still ended by Stop (unless the person's own click began the flow, stampClick).
     * Gating each await instead breaks at the next await added.
     */
    const refused = (cause) => !isCurrent(cause)
        || (!(cause && cause.person) && stopped.has(cause ? cause.chat : currentChat()));
    const isIdle = (chat = currentChat()) => ![...live.values()].some((x) => !x.chat || x.chat === chat);

    /** Tell the busy listeners (the Stop button) that the work of *chat* started or ended. */
    function changed(chat) {
        const c = chat || currentChat();
        busyHooks.slice().forEach((fn) => {
            try { fn({ chat: c, idle: isIdle(c) }); } catch (err) { console.warn('[Stop] a busy listener failed:', err); }
        });
    }

    function register(controller, info) {
        const ids = {};
        STOP_IDS.forEach((k) => { if (info.ids && info.ids[k]) ids[k] = info.ids[k]; });
        const action = info.ids && info.ids.action_id ? String(info.ids.action_id) : '';
        live.set(controller, { chat: info.chat || null, ids, turn: !!info.turn, action });
        marks.releaseButton();                        // a new answer can be stopped again
        changed(info.chat);
    }

    function forget(controller) {
        const entry = live.get(controller);
        if (!entry) return;
        live.delete(controller);
        changed(entry.chat);
    }

    /**
     * Register a live fetch. The returned release() leaves the registry and aborts it (idempotent).
     * info: { chat, ids, turn } -- turn: a Rebuild turn, which the stop POST may name by its action_id.
     */
    function track(controller, info = {}) {
        register(controller, info);
        return function release() {
            forget(controller);
            try { controller.abort(); } catch (_) { /* already ended */ }
        };
    }

    /**
     * The one door for a request that starts AI work (AI_ROUTES). opts.cause: the stamp of the flow it
     * belongs to (none: stamped now -- the person's own click). A cause a Stop has moved past is refused:
     * nothing is sent and it resolves to a stopped result (isStop true, ok false). Otherwise it is
     * tracked for the chat -- Stop aborts it, and the Stop button shows -- until its answer arrives, or
     * with opts.stream until its body ends, and on a failure. opts.controller: the caller's own (the
     * caller may abort it too); init.signal is kept too (withCallerSignal); opts.ids: what the stop
     * POST may carry (session_id, agent_id, action_id); opts.turn: the call begins a turn that its
     * action_id names (the person's /api/send), as a Rebuild stream does.
     */
    function aiFetch(url, init = {}, opts = {}) {
        const chat = String((opts.cause && opts.cause.chat) || opts.chat || currentChat());
        const cause = opts.cause || stamp(chat);
        if (refused(cause)) return Promise.resolve(stoppedResult());
        const controller = opts.controller || new AbortController();
        const turn = opts.turn === true || String(url).split('?')[0] === REBUILD_CHAT;
        register(controller, { chat, ids: opts.ids, turn });
        const signal = withCallerSignal(controller, init.signal);
        const done = () => { signal.unhook(); forget(controller); };
        controller.signal.addEventListener('abort', done, { once: true });
        return new Promise((ok) => ok(e.fetch(url, Object.assign({}, init, { signal: signal.signal })))).then(
            (res) => (opts.stream ? watchBody(res, done) : (done(), res)),
            (err) => { done(); throw err; });
    }

    /** setTimeout that a Stop of *chat* cancels; resolves to fn's result, or undefined when stopped. */
    function later(fn, ms, chat = currentChat()) {
        const s = stamp(chat);
        return new Promise((resolve) => {
            const id = e.startTimer(() => {
                timers.delete(id);
                if (!isCurrent(s)) return resolve(undefined);
                try { resolve(fn()); } catch (err) {
                    console.warn('[Stop] a delayed step failed:', err);
                    resolve(undefined);
                }
            }, ms);
            timers.set(id, { chat, settle: () => resolve(undefined) });
        });
    }

    /**
     * A list of steps (the relay queue): a Stop empties it, and a step stamped before a Stop never runs.
     * A job a flow caused carries that flow's stamp (stopStamp): push() refuses it (returns 0) when the
     * flow was stopped since. A job with no cause is stamped now.
     */
    function queue() {
        let items = [];
        const prune = () => { items = items.filter((job) => isCurrent(job.stopStamp)); };
        return {
            get length() { prune(); return items.length; },
            push(job) {
                if (job && !job.stopStamp) job.stopStamp = stamp();
                if (job && !isCurrent(job.stopStamp)) return 0;
                items.push(job);
                return items.length;
            },
            shift() { prune(); return items.shift(); },
        };
    }

    function onStop(fn) { if (typeof fn === 'function') hooks.push(fn); }
    /** fn({ chat, idle }) whenever work of a chat starts or ends (the Stop button shows while any runs). */
    function onBusy(fn) { if (typeof fn === 'function') busyHooks.push(fn); }
    const endedByStop = (chat = currentChat()) => stopped.has(chat);
    const clearStopped = (chat = currentChat()) => { stopped.delete(chat); };
    /** A stopped flow's request resolves to a stopped result; an aborted fetch rejects with AbortError. */
    const isStop = (err) => !!err && (err.name === 'AbortError' || err.stopped === true);

    function holdAnswer(chat, id) {
        if (!id) return;
        const ids = heldAnswers.get(chat) || new Set();
        ids.delete(id);
        ids.add(id);
        while (ids.size > HELD_ANSWERS_MAX) ids.delete(ids.values().next().value);
        heldAnswers.set(chat, ids);
    }

    /** The answer on screen when *chat* is stopped is a stopped answer (only the open chat is on screen). */
    function holdLastAnswer(chat) {
        const d = e.doc();
        const history = chat === currentChat() && d && typeof d.getElementById === 'function'
            ? d.getElementById('chat-history') : null;
        const answers = history ? history.querySelectorAll('.ai-message[data-msg-id], .chat-turn[data-msg-id]') : [];
        if (answers.length) holdAnswer(chat, answers[answers.length - 1].getAttribute('data-msg-id'));
    }

    const markStopped = (chat) => { if (chat) { stopped.add(chat); holdLastAnswer(chat); } };

    /**
     * May bootstrap's 2 s sweep NOT run the leftover cards of *msgEl* (the last answer) now? Held when
     * the chat is ended by Stop (and that answer is remembered as stopped, so the hold outlasts the
     * latch and the poller's repaint), when it was stopped before, when the page marked it Stopped,
     * and while new work for the chat is on its way (this page's AI call or send, or another device's
     * answer) -- the moment a stopped answer is still the last one after the next send.
     */
    function sweepHeld(msgEl, chat = currentChat()) {
        const has = msgEl && typeof msgEl.getAttribute === 'function';
        const id = has ? msgEl.getAttribute('data-msg-id') : null;
        if (stopped.has(chat)) { holdAnswer(chat, id); return true; }
        if ((id && heldAnswers.has(chat) && heldAnswers.get(chat).has(id))
            || (has && msgEl.getAttribute('data-stopped') === 'true')) return true;
        const w = e.win();
        const arriving = !!(w.ChatSync && typeof w.ChatSync.isTurnInFlight === 'function' && w.ChatSync.isTurnInFlight());
        return !isIdle(chat) || !!w.isSending || arriving;
    }

    /**
     * Stop everything this page started in *chat* (default: the open chat) and tell the server.
     * Returns { chat, done } -- done resolves { ok } once the server has heard (or could not).
     */
    function stopAll(opts = {}) {
        const w = e.win();
        const chat = String(opts.chat || currentChat());
        gens.set(chat, generation(chat) + 1);
        markStopped(chat);
        const ids = {};
        const actions = new Set();
        let unnamed = false;            // a live Rebuild turn with no action_id (a hop, a Continue)
        for (const [controller, entry] of [...live]) {
            if (entry.chat && entry.chat !== chat) continue;
            Object.assign(ids, entry.ids);
            if (entry.turn && !(controller.signal && controller.signal.aborted)) {
                if (entry.action) actions.add(entry.action); else unnamed = true;
            }
            live.delete(controller);
            try { controller.abort(); } catch (_) { /* already ended */ }
        }
        // Name the stream only when this page runs exactly one turn and knows its send (stopall-a's /stop
        // then ends that turn, never the next reply); otherwise every turn of the chat.
        if (actions.size === 1 && !unnamed) ids.action_id = [...actions][0];
        changed(chat);
        for (const [id, t] of [...timers]) {
            if (t.chat !== chat) continue;
            timers.delete(id);
            e.clearTimer(id);
            t.settle();
        }
        const outside = outsideStops.outsideStream(w);   // read before a hook finalizes the outside bubble
        marks.markBubbles(outside);
        hooks.slice().forEach((hook) => {
            try { hook({ chat }); } catch (err) { console.warn('[Stop] a stop step failed:', err); }
        });
        marks.pressButton();
        const done = post.postStop(Object.assign({ chat }, ids));
        outsideStops.stopElsewhere(w, chat, outside);
        return { chat, done };
    }

    return {
        stopAll, track, later, queue, stamp, stampClick, isCurrent, refused, generation, onStop, onBusy,
        aiFetch, postStop: post.postStop, stopSettled: post.stopSettled, sweepHeld,
        endedByStop, markStopped, clearStopped, releaseButton: marks.releaseButton, isIdle, isStop,
    };
}

/** The page's one controller. */
export const stopController = createStopController();
if (typeof window !== 'undefined') window.HRStop = stopController;
