/**
 * external-stream-reconnect.js -- what happens when the page's event feed
 * (the broker EventSource of external-stream-handler.js) opens.
 *
 * phonesend-3 G1 (docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md):
 * the first open is the page starting up. Every later open -- the browser
 * reconnecting by itself after a drop, or connect() making a new feed --
 * means the page may have missed events meanwhile, so it announces
 * 'hyperrelay:stream-reconnected' on document; chat-sync.js and
 * chat-steer.js then ask the server what is true now.
 */

let openedBefore = false;

/** The broker feed opened (EventSource.onopen). */
export function onBrokerOpen() {
    console.log('[ExtStream] Connected to broker');
    if (openedBefore && typeof document !== 'undefined') {
        document.dispatchEvent(new CustomEvent('hyperrelay:stream-reconnected'));
    }
    openedBefore = true;
}
