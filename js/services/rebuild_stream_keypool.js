/**
 * rebuild_stream_keypool.js -- keypool-c2a. The key-pool and dropped-attempt
 * events of the Rebuild stream, shaped for the page.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2-the-page-draws-the-pool.md
 *
 * rebuild_stream_client.js keeps the six `case` labels (the coverage and
 * parity tests read them there) and calls routeKeyPoolEvent() for each; every
 * piece of key-pool and attempt logic and payload shaping lives here.
 *
 *   key_rotated      -> callbacks.onKeyPool('key_rotated', {pool_id, pool_name, from_key, to_key, reason, message})
 *   key_waiting      -> callbacks.onKeyPool('key_waiting', {pool_id, pool_name, next_try_s, message})
 *   pool_paused      -> callbacks.onKeyPool('pool_paused', {pool_id, pool_name, message, reasons, first_back_at, stopped_by_you})
 *                       (each reason: {id, key, kind, back_at}; `id` is the pool member's opaque id, keypool-c2b)
 *   attempt_dropped  -> callbacks.onAttemptDropped({attempt, shown, message})
 *   stream_continued -> callbacks.onStreamContinued({attempt, kept_chars, dropped_thinking, message})
 *   provider_waiting -> callbacks.onProviderWaiting({provider_label, waited_s, message})
 *                       (slowwait: the provider has not started this reply yet; any send, not only a pool's.
 *                       Plan: docs/PLANS/ide-chat-experience/2026-10-29-slowwait-a-slow-start-is-shown-and-stop-works.md)
 *
 * Every one of these events means the model call that was streaming has been
 * cut, so an open thought bubble or progress note is sealed first -- the same
 * as a refusal does -- and the next key's reasoning opens a bubble of its own.
 * The exceptions: an attempt_dropped the person never saw (shown false)
 * changes nothing, an open bubble included (keypool-c2b item 12); and a
 * provider_waiting cuts nothing -- the provider has not started yet -- so
 * it seals nothing either.
 *
 * keypool-c2b also keeps two small pieces of the send here, so the client
 * stays at its size: refusalError() (the error a refused stream request
 * throws: its status, reason and the server's words) and chatModelOverride()
 * (the per-chat model a send carries -- never on a Continue, which sends the
 * paused reply's own model or none).
 *
 * The frames come from our server but their words name keys and pools the
 * person typed, so every field is coerced to its type here and drawn with
 * textContent (live) or escaped (history) by the components.
 */

export const KEY_POOL_EVENTS = Object.freeze(['key_rotated', 'key_waiting', 'pool_paused']);

function text(value) {
    return typeof value === 'string' ? value : '';
}

function finite(value) {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function count(value) {
    const n = finite(value);
    return n === null || n < 0 ? 0 : Math.floor(n);
}

/** One row of the keys-paused card: the member id, a key's NAME, its error kind, its return time. */
export function poolReason(raw) {
    const r = raw && typeof raw === 'object' ? raw : {};
    return { id: text(r.id), key: text(r.key), kind: text(r.kind), back_at: finite(r.back_at) };
}

/**
 * The error a refused stream request throws (HTTP not 200). Its message stays
 * what it always was (the error card classifies it); it also carries the
 * status, the server's `reason` and `error`, and the parsed body, whose
 * `message` is the sentence a person reads (a Continue refusal shows it on the
 * card, js/features/streaming/continue-reply.js).
 */
export function refusalError(status, body, rawText) {
    const err = new Error(`Rebuild stream failed (${status}): ${rawText}`);
    const b = body && typeof body === 'object' && !Array.isArray(body) ? body : {};
    err.status = status;
    err.reason = text(b.reason);
    err.error = text(b.error);
    err.body = b;
    return err;
}

/**
 * The per-(chat, agent) model override a send carries (B5-iii-a), or
 * undefined. A Continue (`continue_of` set) never reads it: it sends the model
 * the paused send used (live) or none, so the server uses the agent's own.
 */
export function chatModelOverride(options) {
    const o = options || {};
    if (o.continue_of !== undefined && o.continue_of !== null) return undefined;
    if (typeof window !== 'undefined' && typeof window.getChatActiveModel === 'function') {
        return window.getChatActiveModel(o.chat, o.agent_id);
    }
    const models = (typeof window !== 'undefined' && window._chatActiveModels) || {};
    const forChat = o.chat ? models[o.chat] : null;
    return forChat ? forChat[o.agent_id] : undefined;
}

/**
 * The per-(chat, agent) reasoning effort override a send carries (modeldefaults
 * part b2, E3), or undefined. Never sent on a Continue, never sent for Claude
 * Code seats, and never sent while capabilities are loading/failed or when the
 * resolved model does not offer that level.
 */
export function chatEffortOverride(options) {
    const o = options || {};
    if (o.continue_of !== undefined && o.continue_of !== null) return undefined;
    if (typeof window !== 'undefined' && window.ChatModelChoice
        && typeof window.ChatModelChoice.resolveSendEffort === 'function') {
        return window.ChatModelChoice.resolveSendEffort(o.chat, o.agent_id);
    }
    const efforts = (typeof window !== 'undefined' && window._chatActiveEfforts) || {};
    const forChat = o.chat ? efforts[o.chat] : null;
    return forChat ? forChat[o.agent_id] : undefined;
}

/**
 * Apply this chat's per-seat model and effort overrides onto a send payload
 * (E3: one function for both; Continue carries neither).
 */
export function applyChatTurnChoices(payload, options) {
    if (!payload || typeof payload !== 'object') return payload;
    const model = chatModelOverride(options);
    if (model) payload.model = model;
    const effort = chatEffortOverride(options);
    if (effort) payload.effort_level = effort;
    return payload;
}

export function rotatedPayload(d) {
    return {
        pool_id: text(d.pool_id), pool_name: text(d.pool_name),
        from_key: text(d.from_key), to_key: text(d.to_key),
        reason: text(d.reason), message: text(d.message),
    };
}

export function waitingPayload(d) {
    const wait = finite(d.next_try_s);
    return {
        pool_id: text(d.pool_id), pool_name: text(d.pool_name),
        // null = the server named no usable wait; the line says "soon"
        next_try_s: wait === null ? null : Math.max(0, wait),
        message: text(d.message),
    };
}

export function pausedPayload(d) {
    const reasons = Array.isArray(d.reasons) ? d.reasons : [];
    return {
        pool_id: text(d.pool_id), pool_name: text(d.pool_name), message: text(d.message),
        reasons: reasons.filter((r) => r && typeof r === 'object').map(poolReason),
        first_back_at: finite(d.first_back_at),
        stopped_by_you: d.stopped_by_you === true,
    };
}

export function droppedPayload(d) {
    return { attempt: count(d.attempt), shown: d.shown === true, message: text(d.message) };
}

export function continuedPayload(d) {
    return {
        attempt: count(d.attempt), kept_chars: count(d.kept_chars),
        dropped_thinking: d.dropped_thinking === true, message: text(d.message),
    };
}

/** A label that is not a usable name reads "the model" (the server's own word for an unknown provider). */
export function providerWaitingPayload(d) {
    const label = text(d.provider_label).trim();
    const waited = finite(d.waited_s);
    return {
        provider_label: label || 'the model',
        waited_s: waited === null ? 0 : Math.max(0, waited),
        message: text(d.message),
    };
}

const POOL_SHAPERS = { key_rotated: rotatedPayload, key_waiting: waitingPayload, pool_paused: pausedPayload };

/** Seal what the cut model call left open (the client's own flags). */
function sealOpenBlocks(client, callbacks) {
    if (client._thoughtActive) {
        client._thoughtActive = false;
        if (callbacks.onThoughtEnd) callbacks.onThoughtEnd({});
    }
    if (client._progressActive) {
        client._progressActive = false;
        if (callbacks.onProgressEnd) callbacks.onProgressEnd({});
    }
}

/**
 * The one call rebuild_stream_client.js makes for the six events.
 * @param {object} client     the RebuildStreamClient (its _thoughtActive / _progressActive flags)
 * @param {string} type       the wire name
 * @param {object} data       the parsed frame
 * @param {object} callbacks  the shared callback surface
 */
export function routeKeyPoolEvent(client, type, data, callbacks) {
    const d = data && typeof data === 'object' ? data : {};
    const cb = callbacks || {};
    if (type === 'provider_waiting') {          // slowwait: nothing was cut, nothing is sealed
        if (cb.onProviderWaiting) cb.onProviderWaiting(providerWaitingPayload(d));
        return;
    }
    // A dropped attempt the person never saw changes nothing (item 12).
    if (!(type === 'attempt_dropped' && d.shown !== true)) sealOpenBlocks(client, cb);
    if (Object.prototype.hasOwnProperty.call(POOL_SHAPERS, type)) {
        if (cb.onKeyPool) cb.onKeyPool(type, POOL_SHAPERS[type](d));
    } else if (type === 'attempt_dropped') {
        if (cb.onAttemptDropped) cb.onAttemptDropped(droppedPayload(d));
    } else if (type === 'stream_continued') {
        if (cb.onStreamContinued) cb.onStreamContinued(continuedPayload(d));
    }
}
