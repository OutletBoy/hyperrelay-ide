/*
 * Integrations > Tailscale: a five-step guide for using HyperRelay from the
 * phone, anywhere (PF-3c decision 8). Every check is read live from this PC
 * through GET /api/phonemode -- on the phone exactly as on the PC
 * (phoneparity, 2026-09-23: the phone reads the same status, step 4 included).
 *
 * Step 5, "Open the IDE on your phone", is the one thing only a phone can do
 * (qrstep D1-D3). The code is IN the step, shown without a button in front of
 * it, because one scan opens the IDE AND signs the phone in: the same picture,
 * the same route, as the Phone mode panel -- drawn only on the PC: on the
 * phone (the route's at_this_pc: false) it gives way to "bookmark this
 * page" (phoneview; SUPERVISOR ruling 2026-09-24). Beside it sit the status
 * lines: open now / last seen (phonelink D6: phone_link.open_now, a last-seen
 * time under 45 seconds old), "Your phone signed in at <time>" once the PC saw
 * a sign-in (tsguide-2; this was step 6 until qrstep), bookmark it, when the
 * address was made, how long the sign-in lasts and what changes it
 * (settings-tailscale-link.js). "Or type the address instead" opens the typed
 * path. "Make a new key" closes the step. The step turns green on what the PC
 * SAW -- phone_seen, times only, no address (this PC's own addresses never
 * count). Step 3 carries the Phone mode on/off switch itself -- the top bar's
 * own call and busy state (settings-tailscale-switch.js).
 *
 * The guide refreshes itself every few seconds while it is open (REFRESH_MS),
 * repainting only when something changed, and stops once it is closed.
 *
 * Render only. This PC's Tailscale name and the phone key are never written
 * to a file, to localStorage, or to a setting; the key is never painted --
 * the address shown is cut before its query string.
 */
'use strict';

import { linkFacts, paintFacts, paintNewKey, requestNewKey } from './settings-tailscale-link.js';
import { switchFacts, paintSwitch, startFlip, offNeedsAsk } from './settings-tailscale-switch.js';

const STATUS_URL = '/api/phonemode';

/* How often an open guide re-reads the checks (phonelink D6). */
const REFRESH_MS = 5000;
/* A guide rendered into a host that never joins the page stops after this many tries. */
const NEVER_SHOWN_TRIES = 3;

const STEPS = Object.freeze([
    { id: 'install', title: 'Install Tailscale on this PC and on your phone',
        help: 'Free from tailscale.com, and from your phone\'s app store.' },
    { id: 'same-account', title: 'Sign in to the same Tailscale account on both',
        help: 'This PC is checked here. On the phone, open Tailscale and make sure it shows the same account.' },
    { id: 'launcher', title: 'Turn on HyperRelay\'s phone-safe launcher',
        help: 'Use the switch here, or start HyperRelay with Start_IDE_For_Phone_EXPOSED.bat. The phone icon in the PC\'s top bar is the same switch.' },
    { id: 'name', title: 'This PC\'s Tailscale name',
        help: 'Read live from Tailscale on this PC. HyperRelay never saves it.' },
    /* One step since qrstep D1: the code carries the address AND the key, so
       one scan does what "open this address" and "enter the phone key" used
       to ask for in two. The id stays 'address' so selectors keep working. */
    { id: 'address', title: 'Open the IDE on your phone',
        help: 'Test from phone: turn the phone\'s Wi-Fi off, keep Tailscale on, then scan the code. This turns green while your phone has the IDE open. The key is never shown here. HyperRelay forgets the sign-in time when it restarts; it comes back by itself the next time your phone opens the IDE.' }
]);

const PILL_TEXT = Object.freeze({
    'done': 'Done',
    'not-yet': 'Not yet',
    'cannot-detect': 'Can\'t detect',
    'checking': 'Checking',
    'waiting': 'Waiting for your phone',
    'open': 'Open now',
    'away': 'Not open now',
    'changed': 'Address changed'
});

const INTRO = 'These checks refresh by themselves while this page is open.';
const FAILED = 'Could not read the checks just now. Press Check again in a moment.';
const OPEN_NOW = 'Your phone is open on the IDE now.';
const LAST_SEEN = 'Not open on your phone right now -- last seen ';
const NEW_KEY_UNKNOWN = 'Check that phone mode is on, then try again.';
const SIGNED_IN_AT = 'Your phone signed in at ';

/* phoneview D1/D2: steps 1-3 (install, same-account, launcher) on the phone.
   The phone reaching this page over Tailscale already proves them; reached
   some other way, they stay unreadable from here -- never a false Done. */
const DONE_OVER_TAILNET = 'Done -- this phone reached your PC over Tailscale.';
const CANNOT_DETECT_ON_PHONE = 'Can\'t detect from the phone. Open Settings on the PC to see this check.';
/* Read on the phone itself, a code to scan would be a picture of the screen
   the person is already holding (qrstep D3; phoneview, SUPERVISOR ruling
   2026-09-24: the code is drawn only on the PC). */
const ON_PHONE_HERE = 'You are on your phone now -- bookmark this page.';
/* Step 5's help, read on the phone: the Wi-Fi test is done by scanning the
   PC's code, so on the phone it says what the step shows instead. */
const ADDRESS_HELP_ON_PHONE = 'This turns green while your phone has the IDE open. The key is never shown here. HyperRelay forgets the sign-in time when it restarts; it comes back by itself the next time your phone opens the IDE.';
const ON_PHONE_UNREAD = 'You are on your phone. The other checks are read on the PC: open Settings there to see them.';

/* The same code and the same route as the Phone mode panel
   (js/components/phone-mode-panel.js), which also shows it inline while phone
   mode is on. It is drawn only on the PC and only while phone mode is on
   (canShowCode); never on the phone. */
const CODE_ROUTE = '/api/phonemode/qr?which=anywhere';
const CODE_ALT = 'A code to point your phone\'s camera at.';
const CODE_CAPTION = 'Point your phone\'s camera at this code. It opens the IDE and signs your phone in.';
const CODE_MISSING = 'The code could not be drawn here. Open Phone mode (the phone icon in the PC\'s top bar) and scan it there, or type the address instead.';

/* The typed path (qrstep D2): for a camera that will not focus, or a person
   who would rather type. Closed until asked for. */
const TYPE_TOGGLE = 'Or type the address instead';
const TYPE_NOTE = 'Your phone will ask for the key from Phone mode (the phone icon in the PC\'s top bar).';

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

/* The address without its key: everything before the first ? or #. */
function keylessAddress(url) {
    var s = String(url || '');
    var cut = s.search(/[?#]/);
    return cut === -1 ? s : s.slice(0, cut);
}

function allPills(value) {
    var out = {};
    STEPS.forEach(function (s) { out[s.id] = value; });
    return out;
}

/* A time the PC noted, in epoch ms, or null. */
function seenAt(seen, field) {
    var v = seen && seen[field];
    return typeof v === 'number' && isFinite(v) ? v : null;
}

/* "6:42 PM" today; with the day when it was not today. The PC's own clock. */
function localTime(ms) {
    var when = new Date(ms);
    var today = new Date().toDateString() === when.toDateString();
    var opts = today ? { hour: 'numeric', minute: '2-digit' }
        : { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' };
    try { return when.toLocaleString(undefined, opts); } catch (_err) { return when.toLocaleString(); }
}

/* Step 5's pill: amber when the address changed, green while the phone is
   open now, neutral once it closed, waiting before any phone was seen. */
function addressPill(address, facts, lastSeen) {
    if (!address) return 'not-yet';
    if (facts.changed) return 'changed';
    if (facts.openNow) return 'open';
    return lastSeen !== null ? 'away' : 'waiting';
}

/* Status -> one pill per step plus what may be shown. Null status = unread.
   Step 5 per addressPill; a sign-in the PC noted is its status line. */
function deriveSteps(status) {
    if (!status || typeof status !== 'object') {
        return { pills: allPills('cannot-detect'), name: '', address: '' };
    }
    var ts = status.tailscale || {};
    var name = typeof ts.name === 'string' ? ts.name : '';
    var address = keylessAddress(status.anywhere_url);
    var on = status.on === true;
    var lastSeen = seenAt(status.phone_seen, 'last_seen_at');
    var signedIn = seenAt(status.phone_seen, 'signed_in_at');
    var facts = linkFacts(status);
    return {
        pills: {
            'install': ts.installed ? 'done' : 'not-yet',
            'same-account': ts.ready ? 'done' : 'not-yet',
            'launcher': on ? 'done' : 'not-yet',
            'name': name ? 'done' : 'cannot-detect',
            'address': addressPill(address, facts, lastSeen)
        },
        name: name,
        address: address,
        seen: {
            // Only a request that passed the gate counts here: it held the key.
            'address': facts.openNow ? OPEN_NOW : (lastSeen === null ? '' : LAST_SEEN + localTime(lastSeen) + '.')
        },
        signedIn: signedIn === null ? '' : SIGNED_IN_AT + localTime(signedIn) + '.',
        facts: address ? facts : null,
        power: switchFacts(status),
        canShowCode: on && !!address,
        canNewKey: on && !!address
    };
}

/* phoneview D1 (2026-09-23): the CGNAT /10 range Tailscale assigns
   (100.64.0.0/10) or a name ending .ts.net -- the page's own host proves it
   arrived over Tailscale, without any new server read. Range edges:
   100.63.255.255 no, 100.64.0.0 yes, 100.127.255.255 yes, 100.128.0.0 no
   (the second octet 64-127 is the /10 block). */
function isTailnetHost(hostname) {
    var h = String(hostname == null ? '' : hostname).trim().toLowerCase();
    if (!h) return false;
    if (h.length > 7 && h.slice(-7) === '.ts.net') return true;
    var m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(h);
    if (!m) return false;
    var octets = [1, 2, 3, 4].map(function (i) { return Number(m[i]); });
    if (octets.some(function (o) { return isNaN(o) || o < 0 || o > 255; })) return false;
    return octets[0] === 100 && octets[1] >= 64 && octets[1] <= 127;
}

/* The page's own hostname -- the phone's own proof of how it arrived, read
   only from window.location, never from a server field. */
function currentHostname() {
    var loc = typeof window !== 'undefined' ? window.location : null;
    return loc && loc.hostname ? loc.hostname : '';
}

/* The guide read on the phone itself. The PC refused the checks because this
   device is not the PC -- and a device reading this page got through the
   gate, so it reached the PC and is signed in. Steps 1-3 (install,
   same-account, launcher) read Done when the page's own host proves it
   arrived over Tailscale (D1); reached some other way, they stay
   cannot-detect with a reason (D2), never a false Done. */
function onPhoneSteps() {
    var pills = allPills('cannot-detect');
    pills['address'] = 'done';
    var viaTailnet = isTailnetHost(currentHostname());
    var reasons = {};
    ['install', 'same-account', 'launcher'].forEach(function (id) {
        if (viaTailnet) {
            pills[id] = 'done';
            reasons[id] = DONE_OVER_TAILNET;
        } else {
            reasons[id] = CANNOT_DETECT_ON_PHONE;
        }
    });
    return { pills: pills, name: '', address: '', onPhone: true, unread: true, viaTailnet: viaTailnet, reasons: reasons };
}

/* The real status, read on the phone (phoneparity: the route answers the
   phone as it answers the PC, and says which one asked -- at_this_pc, from
   the connection itself, never from this page). Everything the PC sees is
   kept, step 5's "Open now" included (this phone is the phone that is open);
   only the code gives way to "bookmark this page" (SUPERVISOR ruling
   2026-09-24), and a step 1-3 the PC reads as Done says the phone's own
   arrival proves its half too. A status that does not say is the PC's view. */
function phoneView(derived, status) {
    if (!status || status.at_this_pc !== false) return derived;
    var out = Object.assign({}, derived, { onPhone: true, canShowCode: false });
    if (isTailnetHost(currentHostname())) {
        var reasons = {};
        ['install', 'same-account', 'launcher'].forEach(function (id) {
            if (derived.pills[id] === 'done') reasons[id] = DONE_OVER_TAILNET;
        });
        out.reasons = reasons;
    }
    return out;
}

function derivedFromStatus(status) {
    return phoneView(deriveSteps(status), status);
}

function copyText(text, button) {
    var nav = typeof globalThis !== 'undefined' ? globalThis.navigator : null;
    var clip = nav && nav.clipboard;
    var done = function (label) {
        button.textContent = label;
        setTimeout(function () { button.textContent = 'Copy'; }, 1500);
    };
    if (!clip || typeof clip.writeText !== 'function') { done('Select and copy'); return; }
    clip.writeText(text).then(function () { done('Copied'); }, function () { done('Copy failed'); });
}

function paintValue(step, kind, text) {
    var line = el('div', 'hr-tailscale-value-line');
    var value = el('code', 'hr-tailscale-value', text);
    value.setAttribute('data-tailscale-value', kind);
    line.appendChild(value);
    var copy = el('button', 'hr-tailscale-copy', 'Copy');
    copy.setAttribute('type', 'button');
    copy.setAttribute('data-tailscale-copy', kind);
    copy.setAttribute('aria-label', kind === 'name' ? 'Copy this PC\'s Tailscale name' : 'Copy the address');
    copy.addEventListener('click', function () { copyText(text, copy); });
    line.appendChild(copy);
    step.appendChild(line);
}

function paintCode(block) {
    var frame = el('div', 'hr-tailscale-code-frame');
    var image = el('img', 'hr-tailscale-code-image');
    image.setAttribute('alt', CODE_ALT);
    image.setAttribute('src', CODE_ROUTE + '&n=' + Date.now());
    var caption = el('p', 'hr-tailscale-code-caption', CODE_CAPTION);
    /* A code that did not draw leaves a sentence, never a broken picture. */
    image.addEventListener('error', function () {
        if (frame.parentNode) frame.parentNode.removeChild(frame);
        caption.textContent = CODE_MISSING;
    });
    frame.appendChild(image);
    block.appendChild(frame);
    block.appendChild(caption);
}

function paintSeen(step, attr, text) {
    var line = el('p', 'hr-tailscale-seen', text);
    line.setAttribute(attr, '1');
    step.appendChild(line);
}

/* "Or type the address instead" (qrstep D2). Opens a panel, so the address
   appearing IS the confirmation. The panel lives inside its own wrapper, so
   opening it lands right under the button, and whether it is open lives on
   the host, so the guide's own refresh keeps it open. */
function paintTypePath(step, address, host) {
    var wrap = el('div', 'hr-tailscale-type');
    var button = el('button', 'hr-tailscale-type-toggle', TYPE_TOGGLE);
    button.setAttribute('type', 'button');
    button.setAttribute('data-tailscale-type-toggle', '1');
    button.setAttribute('aria-expanded', 'false');
    wrap.appendChild(button);
    step.appendChild(wrap);
    var panel = null;
    function open() {
        panel = el('div', 'hr-tailscale-type-panel');
        panel.setAttribute('data-tailscale-type-panel', '1');
        paintValue(panel, 'address', address);
        panel.appendChild(el('p', 'hr-tailscale-type-note', TYPE_NOTE));
        wrap.appendChild(panel);
        button.setAttribute('aria-expanded', 'true');
    }
    button.addEventListener('click', function () {
        if (panel) {
            wrap.removeChild(panel);
            panel = null;
            button.setAttribute('aria-expanded', 'false');
            if (host) host.__typeOpen = false;
            return;
        }
        open();
        if (host) host.__typeOpen = true;
    });
    if (host && host.__typeOpen) open();
}

/* Step 5 on the PC: the code first, the status lines beside it, then the
   typed path. On the phone: "bookmark this page" in place of the code, the
   same status lines, and no typed path (this phone already has the page). */
function paintOpenStep(step, derived, host) {
    var row = el('div', 'hr-tailscale-open');
    /* The status's own bookmark line (paintFacts) already says it on the
       phone; this one stands in only where there is none (the refusal view). */
    if (derived.onPhone && !derived.facts) paintSeen(step, 'data-tailscale-on-phone', ON_PHONE_HERE);
    if (derived.canShowCode) {
        var code = el('div', 'hr-tailscale-code');
        code.setAttribute('data-tailscale-code', '1');
        paintCode(code);
        row.appendChild(code);
    }
    var beside = el('div', 'hr-tailscale-open-facts');
    beside.setAttribute('data-tailscale-open-facts', '1');
    var seen = derived.seen && derived.seen.address;
    if (seen) paintSeen(beside, 'data-tailscale-seen', seen);
    if (derived.signedIn) paintSeen(beside, 'data-tailscale-signed-in', derived.signedIn);
    if (derived.facts) paintFacts(beside, derived.facts);
    if (beside.children.length) row.appendChild(beside);
    if (row.children.length) step.appendChild(row);
    if (derived.address && !derived.onPhone) paintTypePath(step, derived.address, host);
}

function paintStep(list, spec, index, pill, derived, host) {
    var step = el('li', 'hr-tailscale-step');
    step.setAttribute('data-tailscale-step', spec.id);
    var head = el('div', 'hr-tailscale-step-head');
    head.appendChild(el('span', 'hr-tailscale-step-num', String(index + 1)));
    head.appendChild(el('span', 'hr-tailscale-step-title', spec.title));
    var badge = el('span', 'hr-tailscale-pill hr-tailscale-pill--' + pill, PILL_TEXT[pill] || pill);
    badge.setAttribute('data-tailscale-pill', '1');
    badge.setAttribute('data-pill', pill);
    head.appendChild(badge);
    step.appendChild(head);
    if (spec.id === 'name' && derived.name) paintValue(step, 'name', derived.name);
    if (spec.id === 'address') paintOpenStep(step, derived, host);
    if (derived.reasons && derived.reasons[spec.id]) {
        var reason = el('p', 'hr-tailscale-phone-reason', derived.reasons[spec.id]);
        reason.setAttribute('data-tailscale-phone-reason', spec.id);
        step.appendChild(reason);
    }
    step.appendChild(el('p', 'hr-tailscale-help', derived.onPhone && spec.id === 'address' ? ADDRESS_HELP_ON_PHONE : spec.help));
    if (spec.id === 'launcher' && derived.power && host) paintSwitch(step, derived.power, host, switchAction(host));
    if (spec.id === 'address' && derived.canNewKey && host) paintNewKey(step, host, newKeyActions(host));
    list.appendChild(step);
}

function paintIntro(top, derived, opts) {
    var unread = derived.unread && !opts.failed;
    var note = el('p', 'hr-tailscale-intro', opts.failed ? FAILED : (unread ? ON_PHONE_UNREAD : INTRO));
    note.setAttribute('aria-live', 'polite');
    if (opts.failed) note.setAttribute('data-tailscale-failed', '1');
    if (derived.onPhone && !opts.failed) note.setAttribute('data-tailscale-on-phone', '1');
    top.appendChild(note);
}

function paintGuide(host, derived, opts) {
    opts = opts || {};
    empty(host);
    var guide = el('div', 'hr-tailscale-guide');
    guide.setAttribute('data-tailscale-guide', '1');
    var top = el('div', 'hr-tailscale-top');
    paintIntro(top, derived, opts);
    var again = el('button', 'hr-tailscale-recheck', opts.checking ? 'Checking...' : 'Check again');
    again.setAttribute('type', 'button');
    again.setAttribute('data-tailscale-recheck', '1');
    if (opts.checking) again.setAttribute('aria-busy', 'true');
    again.addEventListener('click', function () { recheck(host); });
    top.appendChild(again);
    guide.appendChild(top);
    var list = el('ol', 'hr-tailscale-steps');
    STEPS.forEach(function (spec, i) {
        var pill = opts.checking ? 'checking' : derived.pills[spec.id];
        paintStep(list, spec, i, pill, derived, host);
    });
    guide.appendChild(list);
    host.appendChild(guide);
    host.__lastDerived = derived;
    host.__lastOpts = opts;
    host.__lastView = viewKey(derived, opts);
    return guide;
}

function viewKey(derived, opts) {
    return JSON.stringify({ d: derived, f: !!opts.failed, c: !!opts.checking });
}

/* Repaint only when the answer changed, so nothing moves under the person. */
function paintIfChanged(host, derived, opts) {
    if (host.__lastView === viewKey(derived, opts || {})) return null;
    return paintGuide(host, derived, opts);
}

function repaint(host) {
    return paintGuide(host, host.__lastDerived || deriveSteps(null), host.__lastOpts || {});
}

function focusIn(host, attr) {
    var target = host.querySelector('[' + attr + ']');
    if (target && typeof target.focus === 'function') target.focus();
}

/* Make a new key: ask once, then the same reset the Phone mode panel makes.
   The answer carries the new state, so the guide repaints from it at once. */
function newKeyActions(host) {
    return {
        ask: function () {
            host.__newKey = { phase: 'asking' };
            repaint(host);
            focusIn(host, 'data-tailscale-new-key-confirm');
        },
        cancel: function () {
            host.__newKey = { phase: 'idle' };
            repaint(host);
            focusIn(host, 'data-tailscale-new-key');
        },
        confirm: function () {
            host.__newKey = { phase: 'busy' };
            repaint(host);
            return requestNewKey(host.__tailscaleFetch || defaultFetch).then(function (result) {
                if (!result.ok) {
                    host.__newKey = { phase: 'failed', message: result.message || NEW_KEY_UNKNOWN };
                    repaint(host);
                    return;
                }
                /* The code is on screen in step 5 already; the repaint draws
                   it afresh, which is how the new key's code arrives in place. */
                host.__newKey = { phase: 'done' };
                paintGuide(host, derivedFromStatus(result.status), {});
                var pm = typeof window !== 'undefined' ? window.PhoneMode : null;
                if (pm && typeof pm.refresh === 'function') pm.refresh();
            });
        }
    };
}

/* Step 3's switch: the top bar's own flip, then the guide re-reads the checks
   so every step moves with it. A flip that did not move is kept, with the
   state it left, so the switch can say so (settings-tailscale-switch.js). */
function switchAction(host) {
    return function (on, answer) {
        /* Off from the phone: the first press asks (caret on Cancel); a No
           puts the switch back; only a Yes goes on to the flip. */
        if (on && offNeedsAsk() && answer !== 'yes') {
            host.__offAsk = answer !== 'no';
            repaint(host);
            focusIn(host, host.__offAsk ? 'data-tailscale-off-cancel' : 'data-tailscale-switch');
            return Promise.resolve();
        }
        host.__offAsk = false;
        host.__switching = true;
        host.__switchFailed = null;
        repaint(host);
        var declined = false;
        return startFlip(on, answer === 'yes').then(null, function () { return null; })
            .then(function (result) {
                /* The person answered No to "turn phone mode off?" on the
                   phone: nothing was asked of the PC, so nothing failed. */
                declined = !!(result && result.declined);
                return readView(host);
            })
            .then(function (view) {
                host.__switching = false;
                var power = view.derived && view.derived.power;
                if (power && power.on === on && !declined) {
                    host.__switchFailed = { want: !on, was: on };
                    if (typeof console !== 'undefined') console.warn('[settings-tailscale] phone mode did not change');
                }
                paintGuide(host, view.derived, view.opts);
                focusIn(host, 'data-tailscale-switch');
            });
    };
}

function renderTailscaleGuide(host, status) {
    return paintGuide(host, derivedFromStatus(status), {});
}

function defaultFetch(url, init) {
    var w = typeof window !== 'undefined' ? window : null;
    if (w && typeof w.fetch === 'function') return w.fetch(url, init);
    return fetch(url, init);
}

/* The status -- the same answer on the phone as on the PC (phoneparity).
   A refusal that says the caller is not this PC (the shape the route gave the
   phone before phoneparity) is still the phone: phoneview's view of what its
   arrival proves (onPhoneSteps). Any other refusal or failure throws, and the
   guide says it could not read the checks. */
function readStatus(res) {
    if (!res) throw new Error('no answer');
    if (res.ok) return Promise.resolve(res.json()).then(function (body) { return { status: body }; });
    if (res.status === 403 && typeof res.json === 'function') {
        return Promise.resolve(res.json()).then(function (body) {
            if (body && body.at_this_pc === false && body.this_pc !== true) return { refusedOnPhone: true };
            throw new Error('status 403');
        });
    }
    throw new Error('status ' + res.status);
}

function derivedFor(read) {
    if (read.refusedOnPhone) return onPhoneSteps();
    return derivedFromStatus(read.status);
}

/* One read of the checks as a view; a failed read is a view too ("can't
   detect" on every step -- never done). */
function readView(host) {
    return Promise.resolve()
        .then(function () { return host.__tailscaleFetch(STATUS_URL, { cache: 'no-store', credentials: 'same-origin' }); })
        .then(readStatus)
        .then(function (read) { return { derived: derivedFor(read), opts: {} }; },
            function () { return { derived: deriveSteps(null), opts: { failed: true } }; });
}

function defaultSchedule(fn, ms) {
    var t = setTimeout(fn, ms);
    // Never keeps a Node test process alive; a browser returns a number.
    if (t && typeof t.unref === 'function') t.unref();
    return t;
}

function onPage(host) {
    if (typeof host.isConnected === 'boolean') return host.isConnected;
    var doc = typeof document !== 'undefined' ? document : null;
    var root = doc && doc.documentElement;
    return !!(root && typeof root.contains === 'function' && root.contains(host));
}

/* The next self-refresh, for this loop only: a newer loadAndRender on the
   same host starts its own loop, and this one ends. */
function scheduleRefresh(host, loop) {
    host.__tailscaleSchedule(function () { return refreshTick(host, loop); }, REFRESH_MS);
}

/* Settings renders the guide before it joins the page, so a host that has
   not joined yet gets a few tries; one that joined and left is closed. */
function stillWanted(host) {
    if (onPage(host)) { host.__tailscaleShown = true; return true; }
    if (host.__tailscaleShown) return false;
    host.__tailscaleTries = (host.__tailscaleTries || 0) + 1;
    return host.__tailscaleTries <= NEVER_SHOWN_TRIES;
}

function refreshTick(host, loop) {
    if (host.__tailscaleLoop !== loop || !stillWanted(host)) return Promise.resolve();
    var doc = typeof document !== 'undefined' ? document : null;
    var phase = host.__newKey && host.__newKey.phase;
    if ((doc && doc.hidden) || !onPage(host) || phase === 'asking' || phase === 'busy' || host.__switching
        || host.__offAsk) {
        scheduleRefresh(host, loop);
        return Promise.resolve();
    }
    return readView(host).then(function (view) {
        if (host.__tailscaleLoop !== loop) return;
        paintIfChanged(host, view.derived, view.opts);
        scheduleRefresh(host, loop);
    });
}

/* Paint "checking" now, then the live answer; then keep it fresh on its own
   while it is open. opts.schedule stands in for setTimeout (tests). */
function loadAndRender(host, fetchImpl, opts) {
    host.__tailscaleFetch = typeof fetchImpl === 'function' ? fetchImpl : defaultFetch;
    host.__tailscaleSchedule = (opts && typeof opts.schedule === 'function') ? opts.schedule
        : (host.__tailscaleSchedule || defaultSchedule);
    var loop = (host.__tailscaleLoop || 0) + 1;
    host.__tailscaleLoop = loop;
    host.__tailscaleShown = onPage(host);
    host.__tailscaleTries = 0;
    paintGuide(host, deriveSteps(null), { checking: true });
    return readView(host).then(function (view) {
        paintGuide(host, view.derived, view.opts);
        scheduleRefresh(host, loop);
    });
}

function recheck(host) {
    return loadAndRender(host, host.__tailscaleFetch);
}

export { STEPS, REFRESH_MS, deriveSteps, keylessAddress, renderTailscaleGuide, loadAndRender, recheck, isTailnetHost };
