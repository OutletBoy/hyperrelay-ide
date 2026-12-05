/*
 * Integrations > Tailscale, step 3: the Phone mode on/off switch, in the guide
 * itself (phonelink, SUPERVISOR addendum 2026-09-22 ~9:3x PM, the LA: "there
 * should be an on/off button right there in the settings").
 *
 * It is the top bar's own switch, not a second one: it calls
 * window.PhoneMode.turnOn / turnOff (js/components/phone-mode-toggle.js) and
 * shares its busy state, so the toolbar, the chip, the Phone mode panel and
 * this step can never disagree about whether a flip is in flight. Without
 * window.PhoneMode (a test page) there is no switch, because there would be
 * nothing behind it. On the phone PhoneMode exists and the switch is there
 * (phoneparity, 2026-09-23); Off from the phone asks first, inline, in place
 * of the switch -- the same shape as step 5's Make a new key -- with the caret
 * on Cancel, because a Yes cannot be undone from the phone (SUPERVISOR ruling
 * 2026-09-23; never the browser's own confirm box).
 *
 * Write feedback (universal-ui-spec-completeness): ASYNC-START. The press
 * paints "Working..." with aria-busy at once; completion is the step's pill
 * turning Done / Not yet and the switch's own words changing, and the live
 * region hears the ruled sentence from PhoneMode ("Phone mode is on."). A flip
 * that did not move says so in a role=alert line, and on the console.
 *
 * Render only: this module paints; settings-tailscale.js owns the re-read.
 */
'use strict';

/* The ruled words live in server/phonemode.py UI_TEXT and arrive in the
   status as `text`; these are the same words for a status that lacks them. */
const LABELS = Object.freeze({
    on: 'Turn phone mode on',
    off: 'Turn phone mode off',
    busy: 'Working...'
});

const FAILED = Object.freeze({
    on: 'Phone mode did not turn on. Try again, or use the phone icon in the PC\'s top bar.',
    off: 'Phone mode did not turn off. Try again, or use the phone icon in the PC\'s top bar.'
});

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function phoneMode() {
    var w = typeof window !== 'undefined' ? window : null;
    var pm = w && w.PhoneMode;
    return pm && typeof pm.turnOn === 'function' && typeof pm.turnOff === 'function' ? pm : null;
}

function word(text, key, fallback) {
    var v = text && text[key];
    return typeof v === 'string' && v ? v : fallback;
}

/* What the switch needs from a status this PC read, or null for none. */
function switchFacts(status) {
    if (!status || typeof status !== 'object') return null;
    var text = status.text || {};
    var locked = status.locked_by_launcher === true;
    return {
        on: status.on === true,
        locked: locked,
        lockedNote: locked && typeof status.locked_note === 'string' ? status.locked_note : '',
        labels: {
            on: word(text, 'turn_on_label', LABELS.on),
            off: word(text, 'turn_off_label', LABELS.off),
            busy: word(text, 'busy_label', LABELS.busy)
        }
    };
}

/* True while a flip is in flight here or anywhere else on this page. */
function isBusy(host) {
    var pm = phoneMode();
    return !!(host && host.__switching) || !!(pm && typeof pm.isBusy === 'function' && pm.isBusy());
}

/* Off from here cuts this device off (PhoneMode.offNeedsAsk: the phone). */
function offNeedsAsk() {
    var pm = phoneMode();
    return !!(pm && typeof pm.offNeedsAsk === 'function' && pm.offNeedsAsk());
}

function askWords() {
    var pm = phoneMode();
    var w = pm && typeof pm.offAskWords === 'function' ? pm.offAskWords() : {};
    return {
        ask: w.ask || 'Turn phone mode off? This phone will lose the IDE until phone mode is turned back on at the PC.',
        yes: w.yes || 'Yes, turn it off',
        cancel: w.cancel || 'Cancel'
    };
}

/* The inline ask, in place of the switch while host.__offAsk is set. */
function paintOffAsk(step, flip) {
    var words = askWords();
    var row = el('div', 'hr-tailscale-new-key-row');
    row.setAttribute('role', 'group');
    var ask = el('p', 'hr-tailscale-new-key-ask', words.ask);
    ask.setAttribute('data-tailscale-off-ask', '1');
    row.appendChild(ask);
    var yes = el('button', 'hr-tailscale-new-key hr-tailscale-new-key--confirm', words.yes);
    yes.setAttribute('type', 'button');
    yes.setAttribute('data-tailscale-off-confirm', '1');
    yes.addEventListener('click', function () { flip(true, 'yes'); });
    var no = el('button', 'hr-tailscale-new-key', words.cancel);
    no.setAttribute('type', 'button');
    no.setAttribute('data-tailscale-off-cancel', '1');
    no.addEventListener('click', function () { flip(true, 'no'); });
    row.appendChild(yes);
    row.appendChild(no);
    step.appendChild(row);
}

/* Paint the switch into step 3. `flip` is called with the state it is in now,
   and -- for Off from the phone -- the answer to the ask ('yes' / 'no'). */
function paintSwitch(step, facts, host, flip) {
    if (!facts || !phoneMode()) return;
    var busy = isBusy(host);
    if (host && host.__offAsk && facts.on && !busy) {
        paintOffAsk(step, flip);
        return;
    }
    var line = el('div', 'hr-tailscale-switch-line');
    var button = el('button', 'hr-tailscale-switch',
        busy ? facts.labels.busy : (facts.on ? facts.labels.off : facts.labels.on));
    button.setAttribute('type', 'button');
    button.setAttribute('data-tailscale-switch', '1');
    button.setAttribute('data-state', facts.on ? 'on' : 'off');
    if (busy) button.setAttribute('aria-busy', 'true');
    button.disabled = busy || facts.locked;
    button.addEventListener('click', function () {
        if (button.disabled || isBusy(host) || facts.locked) return;
        flip(facts.on);
    });
    line.appendChild(button);
    step.appendChild(line);
    /* A dead control says why -- the same sentence the chip and panel use. */
    if (facts.locked && facts.lockedNote) {
        var why = el('p', 'hr-tailscale-switch-note', facts.lockedNote);
        why.setAttribute('data-tailscale-switch-locked', '1');
        step.appendChild(why);
    }
    /* Shown only while the switch is still where the failed press left it. */
    var failed = host && host.__switchFailed;
    if (failed && failed.was === facts.on && !busy) {
        var note = el('p', 'hr-tailscale-switch-failed', FAILED[failed.want ? 'on' : 'off']);
        note.setAttribute('data-tailscale-switch-failed', '1');
        note.setAttribute('role', 'alert');
        step.appendChild(note);
    }
}

/* Start the top bar's own flip. Answers a promise that settles when it did.
   `confirmed` carries the person's Yes to the inline ask on the phone. */
function startFlip(on, confirmed) {
    var pm = phoneMode();
    if (!pm) return Promise.resolve(null);
    return Promise.resolve(on ? pm.turnOff(confirmed ? { confirmed: true } : undefined) : pm.turnOn());
}

export { LABELS, FAILED, switchFacts, paintSwitch, startFlip, offNeedsAsk };
