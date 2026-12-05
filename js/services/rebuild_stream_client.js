/**
 * Rebuild Stream Client -- clean-room engine transport
 *
 * Posts to /api/engine-rebuild/chat and consumes the SSE response stream,
 * dispatching typed events to the shared callback surface that app.js
 * provides.  Signature mirrors AgentService.sendMessage so
 * EngineDispatcher can swap transports without touching the caller.
 *
 * SSE event mapping (rebuild engine -> frontend callbacks):
 *   text_delta       -> onText(chunk)
 *   thinking_delta   -> onThoughtStart / onThoughtUpdate(chunk)
 *   progress_delta   -> onProgressStart / onProgress(text) / onProgressEnd (opus55bridge-b)
 *   model_refusal    -> onRefusal (opus55bridge-d)
 *   tool_use         -> onToolStart
 *   tool_result      -> onToolResult(event)
 *   advisor          -> (logged, no callback yet)
 *   handoff          -> onHandoff(event)  -- agent-routing frame
 *   turn_error       -> onError
 *   turn_complete    -> onDone
 *   turn_saved       -> onTurnSaved (server persistence confirmation)
 *   stream_end       -> connection cleanup
 *   compaction       -> onCompaction(event)  -- between-turns context reduction
 *   microcompaction  -> onMicrocompaction(event)  -- redundant-tool-result reduction
 *   context_stats    -> onContextStats(event)  -- per-turn token usage snapshot
 *   context_analysis    -> onContextAnalysis(event)    -- pre-turn context pressure summary
 *   context_suggestions -> onContextSuggestions(event) -- pre-turn advisory list (Sprint 4 D2)
 *   web_search_start -> onWebSearchStart(event)  -- native search began (Slice 1b-RENDER)
 *   web_search_end   -> onWebSearchEnd(event)    -- native search completed
 *   citations        -> onCitations(event)       -- deduped Sources footer
 *   tool_output_delta / tool_running -> ToolLiveOutput (js/components/tool-live-output.js)
 */

import { SSEParser } from '../utils/sse_parser.js';
import { refusalPayload } from './rebuild_stream_payloads.js';
import { routeKeyPoolEvent } from './rebuild_stream_keypool.js';
import { refusalError, chatModelOverride, applyChatTurnChoices } from './rebuild_stream_keypool.js'; // keypool-c2b + modeldefaults-b2
import { stopController, REBUILD_CHAT } from '../features/streaming/stop-controller.js';
import { ToolLiveOutput } from '../components/tool-live-output.js';   // liveout-b2: the live output pane

const REBUILD_ENDPOINT = REBUILD_CHAT;   // stopall-e: the route list lives with the door (AI_ROUTES)
// interrupt-path-fix: the explicit Stop signal endpoint (a client abort alone leaves the
// server pump generating) is posted by js/features/streaming/stop-controller.js (stopall-b).
// C2 Slice D: live mid-stream interaction-mode change. POST here when the user
// flips the mode selector so the server-side mode broker updates for the NEXT
// tool decision. Inert under the force-stamp until Slice E activates the gates.
const REBUILD_SET_MODE_ENDPOINT = '/api/engine-rebuild/set-mode';

// Debug-mode flag: gates both the exhaustiveness lock-down throw (default
// branch) and the convention-runtime violation warnings (duplicate stream_end,
// turn_saved ordering).  This is intentional: both behaviors are development
// aids -- the throw makes contract violations impossible to overlook in
// development; the convention warns surface ordering bugs before they reach
// a user report.  Production builds set this to false, silencing both.
// console.error in the default branch remains active regardless of this flag,
// so monitoring integrations always capture unrecognized events.
// Single-edit toggle: flip only this constant; no other sites need changing.
// If future monitoring requirements call for keeping convention warns active
// in production while suppressing the throw, split this into two flags:
// _DEBUG_THROWS (gates the throw) and _DEBUG_CONVENTION_CHECKS (gates warns).
const _DEBUG_MODE = true;

class RebuildStreamClient {
    constructor() {
        this.endpoint = REBUILD_ENDPOINT;
        this.abortController = null;
        this.isStreamActive = false;
        this._thoughtActive = false;
        this._progressActive = false;  // opus55bridge-b: open progress note
        // interrupt-path-fix: session-identity fields for the abort-time /stop POST.
        this._stopPayload = null;
        // Convention-runtime counter: tracks whether stream_end has been seen
        // in the current SSE session.  Reset at the start of each new session
        // so per-session convention checks do not carry over between requests.
        this._streamEndSeen = false;
    }

    /**
     * Send a chat message to the rebuild engine endpoint.
     *
     * @param {string} message
     * @param {Array}  attachments
     * @param {object} options    -- payload extras (engine_mode, agent_id, ...)
     * @param {object} callbacks  -- shared callback surface (see parity ledger)
     */
    async sendMessage(message, attachments = [], options = {}, callbacks = {}) {
        if (this.isStreamActive) {
            this.abort();
        }

        this.abortController = new AbortController();
        const myController = this.abortController;
        this.isStreamActive = true;
        this._thoughtActive = false;
        this._progressActive = false;  // opus55bridge-b: open progress note
        // Reset per-session convention counter for the new stream session.
        this._streamEndSeen = false;

        const payload = {
            ...options,
            message: message,
            image_attachments: attachments,
            stream: true,
        };

        // B5-iii-a: per-(chat, agent) in-chat model override. Resolve the map
        // keyed on THIS turn's own chat + agent_id -- so an @handoff turn (whose
        // options.agent_id is the HANDED-OFF agent) reads THAT agent's selection,
        // never the previous agent's (per-(chat, AGENT) contract, spec Sec 8).
        // When set, inject `model` onto the turn payload; the backend parser
        // (stream_request_parser.py :572 -> :579) honors a per-request model and
        // otherwise falls back to the agent's durable default_model -- so an
        // unset override just omits the field. Read the global map directly to
        // keep the transport decoupled from the persistence module's load order.
        // NOTE: this is the TURN payload, NOT the _stopPayload stash below.
        // keypool-c2b: a Continue never takes the override (rebuild_stream_keypool.js).
        const _modelOverride = chatModelOverride(options);
        if (_modelOverride) payload.model = _modelOverride;
        applyChatTurnChoices(payload, options);

        // interrupt-path-fix: stash the session-identity fields so abort() can
        // POST /stop under the SAME id the server resolves for this stream. We
        // forward exactly what the server's _resolve_session_id reads
        // (session_id, or the chat + agent_id synthetic-fallback inputs), so the
        // stop flag keys match without the client replicating server logic; + the send's action_id
        // (stopall-e), so a Stop names this stream and never ends the next reply.
        this._stopPayload = { session_id: options.session_id, chat: options.chat,
            agent_id: options.agent_id, action_id: options.action_id };
        const stopInfo = { chat: options.chat, ids: this._stopPayload, turn: true };
        const untrack = stopController.track(myController, stopInfo);   // Stop reaches it during the wait below
        const cause = stopController.stamp(options.chat);   // a Stop from here on refuses the request

        // FIX D1: publish the live session identity CLIENT-SIDE. This transport
        // sends session identity to the server but never announced it locally --
        // it emits no session_start event, so sessionStartHandler (the sole setter
        // of window.activeAgenticSessionId on the chat path) never fires, and its
        // telemetry carries only session_id_hash. Consequence: the audit-history
        // panel and the grants chip both went blind the moment an approval card
        // left the DOM, while the server still held every decision. Mirrors
        // external-stream-handler.js:268, which is where the OTHER transport
        // already does this.
        //
        // A RESUMED turn carries options.session_id; a fresh turn does not (the
        // Rebuild session id is server-issued, and the client first learns it on
        // the approval_request frame -- see _routeEvent). publish() ignores an
        // empty id, so the fresh-turn case is a clean no-op here and is covered
        // there.
        this._publishSessionIdentity(options.session_id, options.chat);

        console.log('[RebuildStreamClient] POST', this.endpoint, 'payload keys:', Object.keys(payload),
            'image_attachments count:', (payload.image_attachments || []).length,
            'first image b64 length:', payload.image_attachments && payload.image_attachments[0] ? (payload.image_attachments[0].data || '').length : 0);

        try {
            const settled = stopController.stopSettled();   // the server hears a Stop before the next message
            if (settled) await settled;
            const response = await stopController.aiFetch(this.endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            }, Object.assign({ cause, controller: myController, stream: true }, stopInfo));
            if (stopController.isStop(response)) return;   // stopped before it was sent

            if (!response.ok) {
                const errorText = await response.text();
                let errorJson = null;
                try { errorJson = JSON.parse(errorText); } catch (_) { /* not JSON */ }

                if (response.status === 501) {
                    const msg = (errorJson && errorJson.error) || 'Rebuild engine is not yet implemented.';
                    console.warn('[RebuildStreamClient] 501:', msg);
                    if (callbacks.onError) {
                        const err = new Error(msg);
                        err.status = 501;
                        callbacks.onError(err);
                    }
                    return;
                }
                throw refusalError(response.status, errorJson, errorText);   // keypool-c2b: status, reason, words
            }

            // Consume the SSE stream via ReadableStream reader
            await this._consumeStream(response.body, callbacks);

        } catch (error) {
            if (error && error.name === 'AbortError') {
                console.log('[RebuildStreamClient] stream aborted');
                return;
            }
            console.error('[RebuildStreamClient] failure:', error);
            if (callbacks.onError) callbacks.onError(error);
        } finally {
            untrack();   // leaves the Stop registry and tears the controller down
            if (this.abortController === myController) {
                this.isStreamActive = false;
                this.abortController = null;
                // Stream reached its natural end -- no stop needed for this id.
                this._stopPayload = null;
                if (callbacks.onDone) callbacks.onDone();
            }
        }
    }

    abort() {
        // interrupt-path-fix: signal the SERVER to halt the pump BEFORE tearing
        // down the local controller (stopall-b: through the page's one Stop, so
        // one stop POST is in flight at a time). Read _stopPayload first: the
        // finally clears it.
        stopController.postStop(this._stopPayload);
        if (this.abortController) {
            try { this.abortController.abort(); } catch (_) { /* noop */ }
            this.isStreamActive = false;
        }
    }

    /**
     * FIX D1: announce the live agentic session id to the shared resolver
     * (window.HRSessionIdentity, js/components/session-identity.js) so the
     * audit-history panel and the active-grants chip can still resolve the
     * session after every approval card has left the DOM.
     *
     * Best-effort by construction: the resolver is a classic script and this is
     * an ES module, so a load-order or bundling regression must degrade to the
     * pre-fix behaviour (the surfaces show their honest unresolved state) rather
     * than throw inside a live stream. An empty id is a no-op in publish().
     *
     * @param {string} [sessionId]
     * @param {string} [chat]
     * @private
     */
    _publishSessionIdentity(sessionId, chat) {
        if (!sessionId) return;
        try {
            const si = (typeof window !== 'undefined') ? window.HRSessionIdentity : null;
            if (si && typeof si.publish === 'function') si.publish(sessionId, chat);
        } catch (_) { /* resolver absent / non-window env -- never break the stream */ }
    }

    /**
     * C2 Slice D: push a live interaction-mode change to the server broker.
     *
     * C2-RCA (2026-07-20, mid-stream mode-switch fix): `identity` is an object,
     * not a bare session id -- a live switch can land BEFORE the Rebuild
     * transport has ever surfaced a session id (it emits no session_start
     * event, and no approval card exists until the first tool pauses).
     * `chat` + `agentId` are known from the moment a turn is sent, independent
     * of any SSE event; the /set-mode route's `_resolve_session_id`
     * (server/routes/stream_request_parser.py) resolves them to the EXACT SAME
     * dispatcher key the just-launched turn's chat POST already resolved --
     * the identical function both paths share. `identity.sessionId`, when
     * present (an explicit id, or the pending approval card's server-issued
     * id), wins server-side; `chat`/`agentId` are the fallback the route
     * already supported but the frontend never fed it.
     *
     * Resolves to `{ ok, status, body }` -- NEVER rejects (a network failure
     * resolves `ok: false`) -- so a caller that must gate local UI state on
     * the server's ACK (never show a mode the server did not confirm) can
     * await this without a try/catch; a caller that doesn't care about the
     * outcome may still ignore the resolved value exactly as before.
     *
     * @param {object} identity        -- { sessionId, chat, agentId } (any subset; all optional)
     * @param {string} mode            -- the frontend mode token (normalized server-side)
     * @param {string} [consent]       -- C2 F3: the typed confirm word ('bypass'). REQUIRED by the
     *                                     route for a live switch to BYPASS; omitted for every other
     *                                     mode. Included in the body only when provided.
     */
    setMode(identity, mode, consent) {
        identity = identity || {};
        const body = { interaction_mode: mode };
        if (identity.sessionId) body.session_id = identity.sessionId;
        if (identity.chat) body.chat = identity.chat;
        if (identity.agentId) body.agent_id = identity.agentId;
        if (consent !== undefined && consent !== null) body.consent = consent;
        return fetch(REBUILD_SET_MODE_ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        }).then(r => r.json().catch(() => null).then(respBody => {
              if (r.ok && respBody && respBody.exit_digest) {
                  import('../components/mode-exit-digest.js')
                      .then(m => m.renderModeExitDigest(respBody.exit_digest))
                      .catch(() => {});
              }
              return { ok: r.ok, status: r.status, body: respBody };
          }))
          .catch(() => ({ ok: false, status: 0, body: null }));   // still best-effort; a network failure surfaces as a non-ok ACK, never throws
    }

    /**
     * Read chunks from the response body and dispatch parsed SSE events.
     * @private
     */
    async _consumeStream(readableStream, callbacks) {
        const reader = readableStream.getReader();
        const decoder = new TextDecoder();
        const parser = new SSEParser();

        try {
            while (true) {
                const { done, value } = await reader.read();
                if (done) break;

                const chunk = decoder.decode(value, { stream: true });
                const events = parser.feed(chunk);
                for (const parsed of events) {
                    this._routeEvent(parsed, callbacks);
                    if (parsed.eventType === 'stream_end') return;
                }
            }

            const remaining = parser.flush();
            for (const parsed of remaining) {
                this._routeEvent(parsed, callbacks);
            }
        } finally {
            try { await reader.cancel(); } catch (_) { /* already closed */ }
        }
    }

    /**
     * Map rebuild engine SSE events to the frontend callback contract.
     * @private
     */
    _routeEvent(parsed, callbacks) {
        const type = parsed.eventType;
        const data = parsed.data || {};

        switch (type) {
            case 'text_delta':
                // Close any open thought bubble before text arrives
                if (this._thoughtActive) {
                    this._thoughtActive = false;
                    if (callbacks.onThoughtEnd) callbacks.onThoughtEnd({});
                }
                // opus55bridge-b: seal an open progress note so the reply
                // starts its own paragraph instead of running on from it.
                if (this._progressActive) {
                    this._progressActive = false;
                    if (callbacks.onProgressEnd) callbacks.onProgressEnd({});
                }
                if (callbacks.onText) callbacks.onText(data.text || '');
                break;

            case 'thinking_delta':
                this._progressActive = false;  // thoughtStart seals the segment
                if (!this._thoughtActive) {
                    this._thoughtActive = true;
                    if (callbacks.onThoughtStart) callbacks.onThoughtStart({});
                }
                if (callbacks.onThoughtUpdate) callbacks.onThoughtUpdate(data.thinking || '');
                break;

            case 'progress_delta':
                // opus55bridge-b: a note the model wrote for the person watching,
                // between tool calls (Anthropic progress-update thinking blocks
                // under display "updates"). NOT reasoning -- it never opens or
                // feeds the thought bubble; an open bubble closes first, exactly
                // as it does before visible text.
                if (this._thoughtActive) {
                    this._thoughtActive = false;
                    if (callbacks.onThoughtEnd) callbacks.onThoughtEnd({});
                }
                if (!this._progressActive) {
                    this._progressActive = true;
                    if (callbacks.onProgressStart) callbacks.onProgressStart({});
                }
                if (callbacks.onProgress) callbacks.onProgress(data.text || '');
                break;

            case 'tool_use':
                this._progressActive = false;  // toolStart seals the segment
                if (callbacks.onToolStart) {
                    callbacks.onToolStart({
                        id: data.tool_use_id,
                        tool: data.name,
                        name: data.name,
                        input: data.input,
                    });
                }
                break;

            case 'tool_result':
                // Passes the parsed SSE payload directly.  Downstream consumers
                // receive the raw frame data; the payload schema is engine-specific
                // (Rebuild: { tool_use_id, content, is_error }).  See rebuild-stream-client.md
                // Known Quirks for the divergence from the Stable engine shape.
                if (callbacks.onToolResult) callbacks.onToolResult(data);
                break;
            case 'tool_output_delta': ToolLiveOutput.onDelta(data); break; // liveout-b2: drawn in the card, never saved
            case 'tool_running': ToolLiveOutput.onRunning(data); break;    // liveout-b2: the 10 s "still running" tick

            case 'advisor':
                console.log('[RebuildStreamClient] advisor event:', data);
                break;

            case 'handoff':
                if (callbacks.onHandoff) {
                    callbacks.onHandoff({
                        source_slug: data.source_slug,
                        target_slug: data.target_slug,
                        target_agent_id: data.target_agent_id,
                        chain: Array.isArray(data.chain) ? data.chain : [],
                        reason: data.reason ?? null,
                        blocked: data.blocked === true,
                        block_reason: data.block_reason ?? null,
                    });
                }
                break;

            case 'input_tokens':
            case 'output_tokens':
                // Token accounting -- no UI callback yet
                break;

            case 'model_refusal':
                // opus55bridge-d: the provider declined (any provider's refusal
                // or safety stop, normalized server-side). Seal an open thought
                // bubble or progress note, then hand the card its words. The
                // server has already dropped the partial reply from the saved
                // chat; the handler drops it from the screen.
                if (this._thoughtActive) {
                    this._thoughtActive = false;
                    if (callbacks.onThoughtEnd) callbacks.onThoughtEnd({});
                }
                this._progressActive = false;
                if (callbacks.onRefusal) callbacks.onRefusal(refusalPayload(data));
                break;

            case 'turn_error':
                if (callbacks.onError) {
                    const err = new Error(data.message || 'Turn error');
                    err.code = data.code;
                    err.retriable = data.retriable;
                    callbacks.onError(err);
                }
                // TODO: EXTRACT (sec-9, modeldefaults-c2): move turn_error event bridge when client is split
                try {
                    if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
                        const aid = data.agent_id || (this._stopPayload && this._stopPayload.agent_id) || '';
                        document.dispatchEvent(new CustomEvent('hr:turnError', { detail: { code: data.code, message: data.message, agent_id: aid } }));
                    }
                } catch (_) { /* non-fatal */ }
                break;

            case 'turn_complete':
                // Close thought bubble if still open
                if (this._thoughtActive) {
                    this._thoughtActive = false;
                    if (callbacks.onThoughtEnd) callbacks.onThoughtEnd({});
                }
                if (this._progressActive) {
                    this._progressActive = false;
                    if (callbacks.onProgressEnd) callbacks.onProgressEnd({});
                }
                break;

            case 'turn_saved':
                // Convention check: turn_saved must arrive before stream_end.
                // If stream_end has already been seen in this session, the
                // ordering contract is violated -- warn and continue processing.
                if (_DEBUG_MODE && this._streamEndSeen) {
                    console.warn(
                        '[RebuildStreamClient] convention violation: turn_saved arrived after stream_end',
                        { turn_id: data.turn_id }
                    );
                }
                if (callbacks.onTurnSaved) {
                    callbacks.onTurnSaved({
                        turn_id: data.turn_id,
                        chat: data.chat,
                        msg_id: data.msg_id,
                    });
                }
                // Sprint 12.7 stop-wipes-response fix (LA Option B 2026-05-21):
                // dispatch a DOM event so the stop reconcile in app.js (and any
                // future consumer) can synchronize on turn-saved without
                // threading a new callback through every dispatch path.
                // Normal stream end fires this; client-aborted stream does NOT
                // because the SSE socket is already closed -- the stop handler
                // uses a fallback timeout for that path.
                try {
                    if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
                        document.dispatchEvent(new CustomEvent('hr:turnSaved', {
                            detail: {
                                turn_id: data.turn_id,
                                chat: data.chat,
                                msg_id: data.msg_id,
                            },
                        }));
                    }
                } catch (_) { /* legacy env / CustomEvent unsupported -- non-fatal */ }
                break;

            case 'stream_end':
                // Convention check: only one stream_end frame is expected per session.
                // A duplicate indicates an emitter bug or double-flush in the backend.
                if (_DEBUG_MODE && this._streamEndSeen) {
                    console.warn(
                        '[RebuildStreamClient] convention violation: multiple stream_end frames in single session'
                    );
                }
                this._streamEndSeen = true;
                // Connection-level sentinel -- _consumeStream exits the read loop on receipt.
                break;

            case 'error':
                // Server-level error frame (not a TurnError)
                if (callbacks.onError) {
                    callbacks.onError(new Error(data.error || 'Stream error'));
                }
                break;

            case 'compaction':
                // Between-turns context compaction notification.
                // Payload carries only PII-safe fields: tokens_saved, success,
                // model_used, session_id_hash (P9 discipline).
                // Full UI rendering is deferred to Sprint 12E; this handler
                // logs the event and forwards it to any registered callback
                // so callers can show a status indicator when ready.
                console.log('[RebuildStreamClient] compaction event:', {
                    tokens_saved: data.tokens_saved,
                    success: data.success,
                    model_used: data.model_used,
                });
                if (callbacks.onCompaction) {
                    callbacks.onCompaction({
                        tokens_saved: data.tokens_saved ?? 0,
                        success: data.success === true,
                        model_used: data.model_used ?? '',
                        session_id_hash: data.session_id_hash ?? '',
                    });
                }
                break;

            case 'microcompaction':
                // Between-turns redundant-tool-result microcompaction notification
                // (Sprint 4 Phase C). Fires AFTER tool_result_storage offload and
                // BEFORE the compact() gate (P3 ordering).
                // Payload carries only PII-safe fields: tokens_saved, success,
                // model_used, session_id_hash (P9 discipline). The summary line
                // replacing the collapsed batch is excluded from the wire frame.
                // Full UI rendering is deferred to Sprint 12E; this handler
                // logs the event and forwards it to any registered callback.
                console.log('[RebuildStreamClient] microcompaction event:', {
                    tokens_saved: data.tokens_saved,
                    success: data.success,
                    model_used: data.model_used,
                });
                if (callbacks.onMicrocompaction) {
                    callbacks.onMicrocompaction({
                        tokens_saved: data.tokens_saved ?? 0,
                        success: data.success === true,
                        model_used: data.model_used ?? '',
                        session_id_hash: data.session_id_hash ?? '',
                    });
                }
                break;

            case 'context_stats':
                // Per-turn context-window usage snapshot (Sprint 4 Phase E).
                // Fires after every successful TurnComplete. Payload carries only
                // PII-safe numeric and strategy-enum fields per the (j) 11-field
                // payload contract (Phase E REWRITE §11):
                //   input_tokens, output_tokens (BILLED sums, not the size),
                //   thinking/tool_result/system/history/manifest_tokens,
                //   soft_limit, hard_limit, strategy, session_id_hash, and
                //   fill (the chat's size as last read, or null; chatsize-c).
                // No free-text content appears in any field.  system/history/
                // manifest tokens are 0 until Phase F wires the breakdown.
                console.log('[RebuildStreamClient] context_stats event:', {
                    input_tokens: data.input_tokens,
                    output_tokens: data.output_tokens,
                    thinking_tokens: data.thinking_tokens,
                    tool_result_tokens: data.tool_result_tokens,
                    system_tokens: data.system_tokens,
                    history_tokens: data.history_tokens,
                    manifest_tokens: data.manifest_tokens,
                    soft_limit: data.soft_limit,
                    hard_limit: data.hard_limit,
                    strategy: data.strategy,
                    fill: data.fill,
                });
                if (callbacks.onContextStats) {
                    callbacks.onContextStats({
                        input_tokens: data.input_tokens ?? 0,
                        output_tokens: data.output_tokens ?? 0,
                        thinking_tokens: data.thinking_tokens ?? 0,
                        tool_result_tokens: data.tool_result_tokens ?? 0,
                        system_tokens: data.system_tokens ?? 0,
                        history_tokens: data.history_tokens ?? 0,
                        manifest_tokens: data.manifest_tokens ?? 0,
                        soft_limit: data.soft_limit ?? 0,
                        hard_limit: data.hard_limit ?? 0,
                        strategy: data.strategy ?? 'normal',
                        session_id_hash: data.session_id_hash ?? '',
                        fill: data.fill ?? null,
                    });
                }
                break;

            case 'context_analysis':
                // Pre-turn context-window pressure summary (Sprint 4 Phase D D1).
                // Emitted once per agent_loop turn at the between-turns analysis gate
                // (Phase F wiring). Payload carries only PII-safe fields: usage_pct
                // (utilization fraction 0.0-1.0), strategy (pressure band string),
                // total_tokens and context_window (integer bounds), session_id_hash
                // (SHA-256 digest). The full component breakdown stays in-process.
                // Full UI rendering (Context Wheel) deferred to Sprint 12E.
                console.log('[RebuildStreamClient] context_analysis event:', {
                    usage_pct: data.usage_pct,
                    strategy: data.strategy,
                    total_tokens: data.total_tokens,
                    context_window: data.context_window,
                });
                if (callbacks.onContextAnalysis) {
                    callbacks.onContextAnalysis({
                        usage_pct: data.usage_pct ?? 0,
                        strategy: data.strategy ?? 'none',
                        total_tokens: data.total_tokens ?? 0,
                        context_window: data.context_window ?? 0,
                        session_id_hash: data.session_id_hash ?? '',
                    });
                }
                break;

            case 'context_suggestions':
                // Pre-turn advisory list from the context_suggestions service
                // (Sprint 4 Phase D D2). Tier-3 hard contract: each suggestion
                // carries only numeric and enumerated fields; the frontend selects
                // advisory-card templates using `kind` as an i18n lookup key.
                // Full Advisory Cards UI rendering is deferred to Sprint 12E.
                console.log('[RebuildStreamClient] context_suggestions event:', {
                    count: Array.isArray(data.suggestions) ? data.suggestions.length : 0,
                });
                if (callbacks.onContextSuggestions) {
                    callbacks.onContextSuggestions({
                        suggestions: Array.isArray(data.suggestions) ? data.suggestions : [],
                        session_id_hash: data.session_id_hash ?? '',
                    });
                }
                break;

            case 'user_question':
                if (callbacks.onUserQuestion) {
                    callbacks.onUserQuestion({
                        session_id: data.session_id ?? '',
                        questions: Array.isArray(data.questions) ? data.questions : [],
                    });
                }
                break;

            case 'approval_request':
                // C2 Slice E1 / A2b: render the in-stream tool-approval card.
                // Field-name note: the tool name is keyed `tool_name` on this
                // event (NOT `name` as on tool_use). `input` is the payload-pinned
                // REAL input -- exactly what executes on accept.
                // decision_* fields (Confinement T0, spec §6.3): the resolved
                // effect -- reason / resolved path / never_auto -- for the
                // effect-not-command card strip.
                //
                // FIX D1 -- the load-bearing publish point. `data.session_id` here
                // is the SERVER-ISSUED id for this session, and this frame is the
                // first place a fresh Rebuild turn learns it (a fresh turn posts no
                // session_id; the server synthesises one from chat + agent_id).
                // Publishing it now is what lets the history panel and the grants
                // chip still resolve the session AFTER the card is removed from the
                // DOM on resolve -- the exact moment they used to go silent, and
                // the exact moment a user opens the panel to see what they just
                // decided.
                this._publishSessionIdentity(
                    data.session_id,
                    (typeof window !== 'undefined' && window.currentChat) ? window.currentChat : '',
                );
                if (callbacks.onApprovalRequired) {
                    callbacks.onApprovalRequired({
                        session_id: data.session_id ?? '',
                        tool_use_id: data.tool_use_id ?? '',
                        tool_name: data.tool_name ?? '',
                        input: data.input ?? {},
                        decision_reason: data.decision_reason ?? '',
                        decision_resolved_path: data.decision_resolved_path ?? null,
                        decision_never_auto: data.decision_never_auto ?? false,
                        // T1-e1 T3: "reach" | "egress" | "" -- which grant-scope
                        // buttons the approval card renders (empty = none).
                        decision_card_kind: data.decision_card_kind ?? '',
                        // A3-R5 (ADR-063): the reviewer's PRIVATE recommendation on a band
                        // card -- verdict + reason + reviewer name. User-render-only; the
                        // model never sees this (it arrives only on the SSE card channel).
                        a3_recommendation: data.a3_recommendation ?? '',
                        a3_recommendation_reason: data.a3_recommendation_reason ?? '',
                        a3_recommendation_reviewer: data.a3_recommendation_reviewer ?? '',
                        // A3-R6 (ADR-064 dec 4): review was expected but the consult failed
                        // after failover -> the subtle "Reviewer unavailable" card hint.
                        a3_reviewer_unavailable: data.a3_reviewer_unavailable ?? false,
                        // realauto-b K9: server-flagged auto-mode pause card.
                        auto_paused: data.auto_paused ?? false,
                    });
                }
                break;

            case 'model_notice': // opus55bridge D7: a setting left off; shown, never saved.
                if (callbacks.onModelNotice) callbacks.onModelNotice(data.text || ''); break;
            case 'reply_model': callbacks.onReplyModel?.(data); break; // modelname-b: the first frame
            case 'key_rotated': case 'key_waiting': case 'pool_paused': // keypool-c2a: shaped and sent on
            case 'attempt_dropped': case 'stream_continued': case 'provider_waiting': // ...keypool.js (slowwait)
                routeKeyPoolEvent(this, type, data, callbacks); break;

            case 'safety_notice':
                // e2-s2a: the small user-only note that a safety measure stopped,
                // held, or reversed something.
                //
                // USER CHANNEL ONLY, and this branch is the whole of its reach on
                // the client. It is deliberately NOT written into the message
                // content, NOT added to any tool-result render, and NOT stored
                // anywhere the next turn's history is built from -- the model must
                // never read a note telling it which guard fired and where the
                // switch lives. Every field is forwarded verbatim; the component
                // decides which of the two cases to paint from `toggleable`.
                if (callbacks.onSafetyNotice) {
                    callbacks.onSafetyNotice({
                        session_id: data.session_id ?? '',
                        feature_id: data.feature_id ?? '',
                        feature_name: data.feature_name ?? '',
                        // The two-case honesty pair. `settings_anchor` is
                        // non-empty only when the user really can switch this
                        // protection off; `floor_text` carries the "there is no
                        // switch for this one" sentence in the other case.
                        toggleable: data.toggleable ?? false,
                        settings_anchor: data.settings_anchor ?? '',
                        floor_text: data.floor_text ?? '',
                        summary: data.summary ?? '',
                        // With session_id this is the Audit Log Viewer's
                        // click-through key.
                        ts: data.ts ?? '',
                    });
                }
                break;
            case 'mention_notes': callbacks.onMentionNotes?.(data); break; // mentionexpand

            case 'approval_keepalive':
                // Heartbeat emitted while an approval is pending (disconnect
                // detector). Deliberately ignored on the frontend; this no-op
                // case exists so the _DEBUG_MODE exhaustiveness lock does not
                // throw once approvals start flowing (E2).
                break;

            // Native web-search render events (Slice 1b-RENDER). xAI's
            // server-side search drives the live search-activity card +
            // Sources footer via the shared webSearchHandlers (stream-controller.js
            // wires onWebSearchStart/End/onCitations -> web-search.js start/end/citations).
            // The payloads ({query} / {sources:[{url,title,index}]}) are read
            // directly by the handlers, so the raw frame data is passed through.
            // Cross-provider divergence is intentional: Claude/Gemini render via
            // the ToolResult card (web-search-result.js); xAI via this path.
            case 'web_search_start':
                if (callbacks.onWebSearchStart) callbacks.onWebSearchStart(data);
                break;

            case 'web_search_end':
                if (callbacks.onWebSearchEnd) callbacks.onWebSearchEnd(data);
                break;

            case 'citations':
                if (callbacks.onCitations) callbacks.onCitations(data);
                break;

            default:
                // Exhaustiveness lock-down: any event name that reaches this branch
                // is not present in the backend catalog and was not handled above.
                // This is a contract violation -- the backend emitted a frame the
                // frontend has no handler for -- so it must surface loudly, not be
                // silently absorbed.  console.error is always active; the throw is
                // gated on _DEBUG_MODE so production builds log but do not crash.
                console.error(
                    '[RebuildStreamClient] unrecognized SSE event -- no handler registered:',
                    type,
                    data
                );
                if (_DEBUG_MODE) {
                    throw new Error(
                        `[RebuildStreamClient] unrecognized SSE event '${type}' has no registered handler. ` +
                        `Add a case branch to _routeEvent() or register the event in the backend catalog.`
                    );
                }
        }
    }
}

export const rebuildStreamClient = new RebuildStreamClient();

/* ------------------------------------------------------------------
 * Callback parity ledger (rebuild engine)
 * ------------------------------------------------------------------
 * Wired callbacks (rebuild engine emits these today):
 *   callbacks.onText           -- text_delta
 *   callbacks.onThoughtStart   -- first thinking_delta
 *   callbacks.onThoughtUpdate  -- subsequent thinking_delta
 *   callbacks.onThoughtEnd     -- transition out of thinking
 *   callbacks.onProgressStart  -- first progress_delta of a note (opus55bridge-b)
 *   callbacks.onProgress       -- progress_delta (note between tool calls)
 *   callbacks.onProgressEnd    -- reply text / turn end after a note
 *   callbacks.onRefusal        -- model_refusal (opus55bridge-d; plain-words card)
 *   callbacks.onModelNotice    -- model_notice (opus55bridge D7; a setting left off, shown as a toast)
 *   callbacks.onToolStart      -- tool_use
 *   callbacks.onToolResult     -- tool_result (SB-3.1, Phase 3 T3 G1)
 *   callbacks.onTurnSaved      -- turn_saved (Sprint 3L-lambda)
 *   callbacks.onHandoff        -- handoff (Sprint 2 Slice 2)
 *   callbacks.onError          -- turn_error / error
 *   callbacks.onDone           -- turn_complete
 *   callbacks.onCompaction      -- compaction (Sprint 4 Phase B; UI deferred to Sprint 12E)
 *   callbacks.onMicrocompaction -- microcompaction (Sprint 4 Phase C; UI deferred to Sprint 12E)
 *   callbacks.onContextStats    -- context_stats (Sprint 4 Phase E; UI deferred to Sprint 12E)
 *   callbacks.onContextAnalysis    -- context_analysis (Sprint 4 Phase D D1; UI deferred to Sprint 12E)
 *   callbacks.onContextSuggestions -- context_suggestions (Sprint 4 Phase D D2; UI deferred to Sprint 12E)
 *   callbacks.onUserQuestion       -- user_question (AskUserQuestion pause/resume)
 *   callbacks.onWebSearchStart     -- web_search_start (Slice 1b-RENDER; xAI native search card)
 *   callbacks.onWebSearchEnd       -- web_search_end (Slice 1b-RENDER)
 *   callbacks.onCitations          -- citations (Slice 1b-RENDER; deduped Sources footer)
 *   callbacks.onApprovalRequired   -- approval_request (C2 Slice E1 / A2b; in-stream tool-approval card)
 *                                     (approval_keepalive heartbeat is a deliberate no-op)
 *   callbacks.onKeyPool / onAttemptDropped / onStreamContinued -- key-pool + attempt events (rebuild_stream_keypool.js; keypool-c2a)
 *   callbacks.onReplyModel({model, model_name}) -- the model answering this reply, its first frame (modelname-b)
 *   callbacks.onKeyPool / onAttemptDropped / onStreamContinued / onProviderWaiting -- key-pool, attempt and slow-start events (rebuild_stream_keypool.js; keypool-c2a, slowwait)
 *
 * Not yet wired (rebuild engine does not emit these yet):
 *   callbacks.onToolDelta / onToolEnd -- Sprint 3 (tool execution streaming)
 *   callbacks.onSessionStart / onAgentSwap / onStagingFlush / onHeartbeat -- later sprints
 *   callbacks.onCheckpointStart/Stage/Complete -- checkpoints
 *   callbacks.onAgentDone / onStatus -- agent lifecycle, status updates
 */
