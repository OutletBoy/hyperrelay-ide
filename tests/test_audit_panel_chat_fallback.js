// tests/test_audit_panel_chat_fallback.js
//
// D4 rider (client half) -- when no session id can be RESOLVED, the audit panel
// asks by `chat` instead of by a session id it does not have.
//
// WHY A SEPARATE FILE FROM test_audit_history_panel.js. That suite is the
// panel's RENDER contract and needs the full nested-innerHTML DOM shim to
// discriminate textContent from markup. This one asserts a single thing about
// the REQUEST -- the URL the panel puts on the wire -- so it loads the same two
// real components against a deliberately minimal document: the panel's public
// refresh() runs its fetch without rendering while the panel is closed, which
// is exactly the seam under test and nothing else. Keeping it separate also
// leaves that suite's 73 assertions unmoved.
//
// THE ASSERTION IS THE WIRE PAYLOAD, NOT THE DOM. A DOM assertion can pass
// under the very refactor it exists to catch (measured on T2). What is
// load-bearing here is which QUERY PARAM goes out, so every case below reads
// the captured URL. The two branches must be mutually exclusive: a panel that
// sent BOTH params would satisfy a naive "contains chat=" check while quietly
// pinning the read to an unresolvable id server-side.
//
// Run: node tests/test_audit_panel_chat_fallback.js

'use strict';

const fs = require('fs');
const path = require('path');

let _passed = 0;
let _failed = 0;
function assert(condition, label) {
    if (condition) {
        _passed += 1;
        console.log(`  PASS  ${label}`);
    } else {
        _failed += 1;
        console.log(`  FAIL  ${label}`);
    }
}

const AUDIT_ENDPOINT = '/api/engine-rebuild/audit';

// ----------------------------------------------------------------------
// Minimal environment. The panel mounts its button at load; getElementById
// returns null for the mount root, so _ensureButton bails and no DOM is built.
// refresh() is public and renders nothing while the panel is closed.
// ----------------------------------------------------------------------
const calls = [];
global.fetch = (url) => {
    calls.push(url);
    return Promise.resolve({ ok: true, json: () => Promise.resolve({ entries: [] }) });
};

const _store = Object.create(null);
global.localStorage = {
    getItem: (k) => (Object.prototype.hasOwnProperty.call(_store, k) ? _store[k] : null),
    setItem: (k, v) => { _store[k] = String(v); },
    removeItem: (k) => { delete _store[k]; },
};

global.document = {
    readyState: 'complete',
    getElementById: () => null,
    querySelectorAll: () => [],          // source 2 of the resolver: no cards
    createElement: () => ({ style: {}, setAttribute() {}, appendChild() {} }),
    body: { appendChild() {} },
    addEventListener() {},
    removeEventListener() {},
};

global.window = global;

const PROJECT_ROOT = path.join(__dirname, '..');
// LOAD ORDER IS THE CONTRACT (index.html wires the resolver first).
eval(fs.readFileSync(path.join(PROJECT_ROOT, 'js', 'components', 'session-identity.js'), 'utf-8'));
eval(fs.readFileSync(path.join(PROJECT_ROOT, 'js', 'components', 'audit-history-panel.js'), 'utf-8'));

assert(window.HRSessionIdentity && typeof window.HRSessionIdentity.resolve === 'function',
    '0.1 the shared resolver loaded first');
assert(window.AuditHistoryPanel && typeof window.AuditHistoryPanel.refresh === 'function',
    '0.2 the panel exposes refresh()');

/** Run one refresh and return the URL it fetched. */
async function urlFor() {
    calls.length = 0;
    await window.AuditHistoryPanel.refresh();
    return calls.length === 1 ? calls[0] : `<${calls.length} calls>`;
}

function params(url) {
    const q = String(url).split('?')[1] || '';
    const out = Object.create(null);
    q.split('&').filter(Boolean).forEach((pair) => {
        const i = pair.indexOf('=');
        const k = i === -1 ? pair : pair.slice(0, i);
        out[k] = i === -1 ? '' : decodeURIComponent(pair.slice(i + 1));
    });
    return out;
}

(async function run() {
    // --- 1 -----------------------------------------------------------------
    // The RESOLVED path is unchanged. Asserted first and asserted for ABSENCE
    // of `chat` too: sending both would keep this test green while making the
    // fallback dead weight.
    console.log('\n1. a RESOLVED session still asks by session_id');
    {
        window.currentChat = 'resolved-chat.json';
        window.HRSessionIdentity.publish('server-minted-id', 'resolved-chat.json');

        const p = params(await urlFor());
        assert(p.session_id === 'server-minted-id',
            `1.1 the request carries the resolved session_id (got ${JSON.stringify(p.session_id)})`);
        assert(!('chat' in p),
            '1.2 ... and does NOT also send chat -- an explicit id wins server-side, so a '
            + 'second identity on the wire could only ever disagree with it');
    }

    // --- 2 -----------------------------------------------------------------
    // THE GAP. A fresh bypass/auto turn: no global, no approval card, and a
    // stored stamp belonging to a DIFFERENT chat (the resolver's bound), so
    // resolve() returns '' while the user is demonstrably in a chat.
    console.log('\n2. an UNRESOLVED session asks by chat (the fresh-turn / no-card case)');
    {
        window.activeAgenticSessionId = null;
        window.currentChat = 'a fresh chat.json';
        window.activeAgentId = '';

        assert(window.HRSessionIdentity.resolve() === '',
            '2.0 (precondition) the shared resolver genuinely cannot resolve this session');

        const url = await urlFor();
        const p = params(url);
        assert(String(url).indexOf(AUDIT_ENDPOINT) === 0,
            `2.1 it still hits the audit route (got ${JSON.stringify(url)})`);
        assert(p.chat === 'a fresh chat.json',
            `2.2 the request carries the CHAT, url-encoded (got ${JSON.stringify(p.chat)})`);
        assert(!('session_id' in p),
            '2.3 ... and sends no session_id at all -- an empty session_id param would win '
            + 'over chat on the server and re-blind the read');
    }

    // --- 3 -----------------------------------------------------------------
    // agent_id rides along when the page knows it: it is the resolver's
    // fallback input for a PRE-MINT chat, and omitting it there would key the
    // read to `<chat>__default` while the writer used `<chat>__<agent>`.
    console.log('\n3. agent_id rides along when known, and is omitted when not');
    {
        window.activeAgentId = 'gemini';
        const withAgent = params(await urlFor());
        assert(withAgent.agent_id === 'gemini',
            `3.1 a known active agent is forwarded (got ${JSON.stringify(withAgent.agent_id)})`);

        window.activeAgentId = '';
        const withoutAgent = params(await urlFor());
        assert(!('agent_id' in withoutAgent),
            '3.2 an unknown agent sends no empty agent_id -- the server default is not ours to guess');
    }

    // --- 4 -----------------------------------------------------------------
    // The genuinely-unresolvable case still exists. No session, no chat: there
    // is nothing to ask about, and the panel must NOT invent an identity.
    console.log('\n4. no session AND no chat is still genuinely unresolvable');
    {
        window.activeAgenticSessionId = null;
        window.currentChat = '';
        window.activeAgentId = '';

        const p = params(await urlFor());
        assert(!p.chat,
            `4.1 no chat is sent when the page does not have one (got ${JSON.stringify(p.chat)})`);
        assert(!p.session_id,
            '4.2 and no session id is invented');
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed === 0 ? 0 : 1);
})();
