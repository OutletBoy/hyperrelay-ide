// tests/test_approval_steer_vocabulary.js
//
// Approval-surface FIX D3 -- the STEER VOCABULARY, asserted as ONE contract
// across the two files that carry it.
//
// WHAT WAS WRONG. The steer path's own wording never said what the path does.
// Verified at source: "Other" POSTs `action:'steer'`, the tool DOES NOT RUN,
// and server/engine_rebuild/agent_runner.py's _compose_steer tells the model
// "The user did not approve this tool call as proposed ... The original tool
// call did not run." The button said "Other"; the input said "New instructions
// for the assistant..."; the history badge said "steered". A user could
// reasonably type "yes, go ahead" into that box and expect execution. Nothing
// runs.
//
// WHY ONE FILE FOR TWO COMPONENTS -- and why this file is not redundant with
// the per-component suites. The invariant is not "the button says X" or "the
// badge says Y" independently; it is that the button, the input, and the
// history badge AGREE. A user clicks a button that says No, then opens their
// security history: it must not report a word they never chose. Split across
// two suites, each half can be changed alone and stay green -- which is
// exactly the vocabulary split ("auto-ran" vs "steered") that this surface
// already spent two rounds closing. This file is the tripwire that fails when
// only one half moves. Mutation proof (d) reverts the badge while leaving the
// button relabeled; group 4 is what must go red.
//
// Instrument choice. These are STRING-FIDELITY assertions, so they read the
// component sources directly -- the same instrument
// tests/test_hover_tray_copy_reference_fidelity.js uses for the same class of
// claim. That is deliberate rather than lazy: the RENDER of these surfaces is
// already behaviorally covered (tests/test_approval_card_modifier.js drives
// the real Other button and the real steer reveal; group 2 of
// tests/test_audit_history_panel.js renders the real steered row through the
// real panel and asserts its badge text). What NEITHER of those can see is
// whether the three strings still form one honest sentence. That is a
// cross-file text invariant, and text is what proves it.
//
// WIDENED 2026-07-26 -- THE EM-DASH SWEEP (group 7) AND THE MODIFIER HINT
// (group 6).
//
// The copy pass of 2026-07-25 removed ONE load-bearing em dash (the third
// button's) and left eight more standing on the same surface, five of them
// load-bearing -- including 'No — review it yourself' in the reviewer-
// recommendation row of the same card, the identical shape to the string that
// was read aloud as a run-on. Fixing one instance of a defect and leaving its
// siblings is what group 7 exists to make impossible from here on.
//
// THE RULE IT ENFORCES: no user-facing string on this surface may contain an
// em dash (U+2014). Not "no load-bearing dash" -- the CHARACTER, banned
// outright. A mechanical test cannot judge whether a given dash carries
// grammar, and an allowlist of "safe" dashes is a hole that grows with every
// well-argued exception.
//
// WHY IT ITERATES RATHER THAN HAND-LISTS. Group 7 does not enumerate strings.
// It extracts EVERY string literal from both components with a small scanner
// (single/double quotes plus template-literal text chunks, comments and regex
// literals skipped) and asserts the character is absent from all of them. A
// hand-listed sweep is exactly what the manual enumeration was, and the manual
// enumeration missed 'Ran once — nothing was remembered.' Mutation proof (c)
// -- adding a NEW dashed string to one of the swept maps -- is the one that
// discriminates the two designs; proof (b) passes for either.
//
// Run: node tests/test_approval_steer_vocabulary.js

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

// ----------------------------------------------------------------------
// The locked strings.
//
// COPY PASS 2026-07-25 -- the dash is GONE from both, and here is why it is
// asserted as an absence rather than merely replaced. The button read
// "No — do this instead". The product owner read it aloud as "No do this
// instead": at the shipped size and weight the em dash did not visually
// register, so the label parsed as a run-on. A label whose grammar is carried
// entirely by a dash is fragile across fonts, zoom levels, and reduced vision
// -- the punctuation IS the sentence boundary, and punctuation is the first
// thing to disappear. The replacements state the action in words that survive
// losing every mark: "Deny with instructions" / "denied with instructions".
//
// The em dash in the RETIRED constants below is written as an explicit —
// escape on purpose, so a re-introduction with a mangled encoding still fails
// here instead of slipping through as a different byte sequence.
// ----------------------------------------------------------------------

const BUTTON_LABEL = 'Deny with instructions';
const STEER_PROMPT = "The tool won't run. Tell the AI what to do instead.";
const STEERED_BADGE = 'denied with instructions';
const DENIED_BADGE = 'denied';

// The strings this fix RETIRES. Their absence is asserted, not just the new
// strings' presence: a component that carried both would read as fixed in a
// grep and still show the old word to a user on one of its paths.
const RETIRED_BUTTON_LABEL = '>Other<';
const RETIRED_DASH_BUTTON_LABEL = 'No — do this instead';
const RETIRED_STEER_PROMPT = 'New instructions for the assistant';
const RETIRED_BADGE = "text: 'steered'";
const RETIRED_DASH_BADGE = "text: 'denied — with instruction'";

// ----------------------------------------------------------------------
// The 2026-07-26 sweep + hint (groups 6-8).
//
// EM_DASH is written as an explicit \u escape, never as the glyph: this file's
// whole job in group 7 is to detect that character, and a literal glyph here
// would be indistinguishable from the thing under test if the file's own
// encoding were ever mangled.
// ----------------------------------------------------------------------

const EM_DASH = '\u2014';

// Part A -- the modifier row's persistent hint. Three sentences, periods, no
// dash of any kind: the row says what it GRANTS (a location, not a decision)
// and what that means in each mode family. Load-bearing content lives in this
// visible line; the tooltip below carries only the two footnotes.
const HINT_TEXT = "Grants the location. In Ask First you'll still be asked each time."
    + ' In auto modes the agent can proceed here without stopping.';
const HINT_FOOTNOTES = 'The A3 overseer can still independently review a promoted action.'
    + ' Session grants end with the session.';

// Part B -- the eight rewordings, at the sites the census found them.
const REC_ALLOW = 'Yes. Allow it.';
const REC_CARD = 'No. Review it yourself.';
const REC_REFUSE = 'No. Advise against it.';
const MANAGE_POINTER = 'Manage in Grants.';
const DENY_NOTE = 'Denied this time. Nothing was remembered.';
const RC_ACCEPT_NOTE = 'Ran once. Nothing was remembered.';
const PANEL_UNRESOLVED = 'No active session. Start a chat and take an action.';
const BADGE_APPROVED_ONCE = 'approved once';

// Their retired forms, asserted absent AS CODE LITERALS. The prose comments in
// both components deliberately KEEP their em dashes (they are provenance --
// "it was X" is unreadable with the X removed), which is precisely why every
// assertion below carries a `label:` / `text:` / `= ` prefix: a comment
// mentioning the old string must not be able to satisfy or to fail one.
const RETIRED_DASHED = [
    ["label: 'Yes " + EM_DASH + " allow'", 'the allow recommendation label'],
    ["label: 'No " + EM_DASH + " review it yourself'", 'the card recommendation label'],
    ["label: 'No " + EM_DASH + " advise against'", 'the refuse recommendation label'],
    ["_MANAGE_POINTER = '" + EM_DASH + " manage in Grants'", 'the Grants pointer'],
    ["text: 'Denied this time " + EM_DASH + " nothing was remembered.'", 'the deny dismissal note'],
    ["text: 'Ran once " + EM_DASH + " nothing was remembered.'", "the Reviewer's-Choice accept note"],
    ["UNRESOLVED_COPY = 'No active session " + EM_DASH + " start a chat and take an action.'",
        "the panel's unresolved empty state"],
    ["text: 'approved " + EM_DASH + " once'", 'the accepted:once badge'],
];

const PROJECT_ROOT = path.join(__dirname, '..');
const CARD_PATH = path.join(PROJECT_ROOT, 'js', 'components', 'rebuild-approval-card.js');
const PANEL_PATH = path.join(PROJECT_ROOT, 'js', 'components', 'audit-history-panel.js');
const RUNNER_PATH = path.join(PROJECT_ROOT, 'server', 'engine_rebuild', 'agent_runner.py');
// The SIBLING approval surface, added 2026-07-31 BEFORE the copy that needed it.
// The em-dash rule was written for the surface where the defect was found and
// scoped to that surface; the Settings Security tab is the other place the user
// reads the same kind of consequence copy, and e2-s1's R4 round is about to write
// a large volume of new user-facing strings into it. Both files measured ZERO em
// dashes at the moment this was added -- so this guard is not remediating a
// defect, it is closing a CLEAN surface before the copy lands, which is the only
// time the cost is one line instead of an eye-audit.
const SEC_TAB_PATH = path.join(PROJECT_ROOT, 'js', 'components', 'settings-tabs', 'security-tab.js');
const SEC_ALERT_PATH = path.join(PROJECT_ROOT, 'js', 'components', 'settings-tabs', 'security-alert.js');

function readOrEmpty(p) {
    return fs.existsSync(p) ? fs.readFileSync(p, 'utf-8') : '';
}

// ----------------------------------------------------------------------
// The string-literal scanner behind group 7's sweep.
//
// It walks the source once, tracking whether it is in code, a line comment, a
// block comment, a quoted string, a template literal, or a regex literal, and
// returns the TEXT of every string literal it passes -- template literals
// contributing each of their static text chunks, with `${...}` expressions
// treated as code (so literals nested inside an interpolation are collected
// too, and the braces stay balanced).
//
// WHY A SCANNER AND NOT A REGEX OR A COMMENT-STRIP-THEN-GREP:
//   * A regex over the raw file cannot tell a string from a comment, and both
//     components deliberately keep em dashes in their comments as provenance
//     ("it was 'denied — with instruction'"). Flagging those would force the
//     history to be deleted to make the test pass.
//   * Comment-strip-then-grep breaks on the first `//` inside a string literal
//     (a future `https://` URL), and it would silently start passing.
//   * The scanner also has to skip REGEX literals: `_esc` contains
//     `.replace(/'/g, '&#39;')`, and a naive quote scanner reads that `'` as a
//     string opener and desynchronizes from there to the end of the file.
// Assertions 7.1 and 7.4 exist to catch a scanner that has gone blind: a
// sweep that returns nothing passes vacuously, which is the one failure mode
// this instrument has.
// ----------------------------------------------------------------------
function extractStringLiterals(src) {
    const out = [];
    // The context stack. The base frame is code; a `${` pushes a code frame
    // whose closing brace pops it, and a backtick pushes a template frame.
    const stack = [{ kind: 'code', brace: 0 }];
    let lastSig = '';   // last significant code char -- regex-vs-division tell
    let i = 0;
    const n = src.length;

    const push = (s) => { if (String(s).trim().length > 0) out.push(String(s)); };

    while (i < n) {
        const top = stack[stack.length - 1];
        const c = src[i];

        if (top.kind === 'tpl') {
            if (c === '\\') { top.buf += c + (src[i + 1] || ''); i += 2; continue; }
            if (c === '`') { push(top.buf); stack.pop(); lastSig = '`'; i += 1; continue; }
            if (c === '$' && src[i + 1] === '{') {
                push(top.buf);
                top.buf = '';
                stack.push({ kind: 'code', brace: 1 });
                lastSig = '{';
                i += 2;
                continue;
            }
            top.buf += c;
            i += 1;
            continue;
        }

        // --- code context ---
        if (c === '/' && src[i + 1] === '/') { while (i < n && src[i] !== '\n') i += 1; continue; }
        if (c === '/' && src[i + 1] === '*') {
            i += 2;
            while (i < n && !(src[i] === '*' && src[i + 1] === '/')) i += 1;
            i += 2;
            continue;
        }
        if (c === '/' && !/[A-Za-z0-9_$)\]]/.test(lastSig)) {
            // A regex literal, not a division. Consume it (honouring escapes and
            // character classes) so its quote characters never open a string.
            i += 1;
            let inClass = false;
            while (i < n) {
                const d = src[i];
                if (d === '\\') { i += 2; continue; }
                if (d === '[') inClass = true;
                else if (d === ']') inClass = false;
                else if (d === '/' && !inClass) { i += 1; break; }
                else if (d === '\n') break;
                i += 1;
            }
            while (i < n && /[a-z]/.test(src[i])) i += 1;   // flags
            lastSig = '/';
            continue;
        }
        if (c === "'" || c === '"') {
            const quote = c;
            let buf = '';
            i += 1;
            while (i < n && src[i] !== quote) {
                if (src[i] === '\\') { buf += src[i] + (src[i + 1] || ''); i += 2; continue; }
                buf += src[i];
                i += 1;
            }
            i += 1;
            push(buf);
            lastSig = quote;
            continue;
        }
        if (c === '`') { stack.push({ kind: 'tpl', buf: '' }); i += 1; continue; }
        if (c === '{') { top.brace += 1; lastSig = c; i += 1; continue; }
        if (c === '}') {
            top.brace -= 1;
            if (top.brace === 0 && stack.length > 1) stack.pop();   // end of a `${...}`
            lastSig = c;
            i += 1;
            continue;
        }
        if (!/\s/.test(c)) lastSig = c;
        i += 1;
    }
    return out;
}

/** Every swept literal that still carries an em dash, with its own text. */
function dashOffenders(src) {
    return extractStringLiterals(src).filter((s) => s.indexOf(EM_DASH) !== -1);
}

const card = readOrEmpty(CARD_PATH);
const panel = readOrEmpty(PANEL_PATH);
const runner = readOrEmpty(RUNNER_PATH);
const secTab = readOrEmpty(SEC_TAB_PATH);
const secAlert = readOrEmpty(SEC_ALERT_PATH);

function run() {
    assert(card.length > 0, '0.1 js/components/rebuild-approval-card.js is readable');
    assert(panel.length > 0, '0.2 js/components/audit-history-panel.js is readable');
    assert(runner.length > 0, '0.3 server/engine_rebuild/agent_runner.py is readable');

    // --- 1 -------------------------------------------------------------------
    console.log('\n1. the BUTTON says what the path does (refusal, not a vague third option)');
    {
        assert(card.indexOf('>' + BUTTON_LABEL + '<') !== -1,
            `1.1 the card RENDERS the exact label "${BUTTON_LABEL}" -- asserted as the text `
            + 'node between the tags, so a comment or a doc-string mentioning the words '
            + 'cannot satisfy it');
        assert(card.indexOf(RETIRED_BUTTON_LABEL) === -1,
            '1.2 the bare "Other" button label is GONE (asserted as the absence of the '
            + 'rendered `>Other<` text node, so a leftover path cannot still show it)');
        assert(card.indexOf('rac-btn-other') !== -1,
            '1.3 the CLASS is unchanged -- this is a copy change, not a selector change; '
            + 'the corpus and the modifier regression suite both key on .rac-btn-other');
        assert(card.indexOf('>' + RETIRED_DASH_BUTTON_LABEL + '<') === -1,
            `1.4 the dash-carried label "${RETIRED_DASH_BUTTON_LABEL}" is GONE from the `
            + 'rendered button -- it was read aloud as a run-on ("No do this instead") '
            + 'because the em dash did not visually register');
        assert(BUTTON_LABEL.indexOf('—') === -1
            && BUTTON_LABEL.indexOf('–') === -1
            && BUTTON_LABEL.indexOf('-') === -1,
            '1.5 the label carries NO dash of any kind (em, en, or hyphen): its grammar '
            + 'must survive a font, a zoom level, or an eye that drops thin marks');
    }

    // --- 2 -------------------------------------------------------------------
    console.log('\n2. the STEER INPUT states the consequence, in the placeholder AND the aria-label');
    {
        const occurrences = card.split(STEER_PROMPT).length - 1;
        assert(occurrences >= 2,
            `2.1 the exact copy "${STEER_PROMPT}" appears at least twice -- once for the `
            + `placeholder and once for the aria-label (found ${occurrences})`);
        assert(card.indexOf('aria-label="' + STEER_PROMPT + '"') !== -1
            || card.indexOf("aria-label='" + STEER_PROMPT + "'") !== -1,
            '2.2 it is the aria-label specifically -- a sighted-only fix would leave a screen '
            + 'reader hearing the old promise that something would run');
        assert(card.indexOf('placeholder="' + STEER_PROMPT) !== -1
            || card.indexOf("placeholder='" + STEER_PROMPT) !== -1,
            '2.3 ... and the placeholder specifically');
        assert(card.indexOf(RETIRED_STEER_PROMPT) === -1,
            '2.4 the old "New instructions for the assistant" copy is gone from BOTH');
    }

    // --- 3 -------------------------------------------------------------------
    // The claim the strings make must be the claim the server acts on. If
    // _compose_steer ever started executing the tool, this copy would become a
    // lie -- so the copy's premise is pinned to the server text that states it.
    console.log('\n3. the copy\'s PREMISE is true at the server -- the tool really does not run');
    {
        assert(runner.indexOf('The original tool ') !== -1
            && runner.indexOf('call did not run.') !== -1,
            '3.1 _compose_steer still tells the model the original tool call did not run '
            + '(the fact the new UI copy asserts to the user)');
        assert(runner.indexOf('_outcome = "steered"') !== -1,
            '3.2 the audit TOKEN is still the literal "steered" -- D3 changed DISPLAY text '
            + 'only; the server contract, the stored history, and every existing reader of '
            + 'that token are untouched');
    }

    // --- 4 -------------------------------------------------------------------
    // THE LOAD-BEARING GROUP -- mutation proof (d) targets exactly this.
    console.log('\n4. the HISTORY BADGE moved WITH the button -- one refusal family, two members');
    {
        // Asserted as the CODE LITERAL, not the bare string. Measured during
        // mutation proof (d): reverting the badge text left 4.1 green, because
        // the new wording still appeared in the file -- in the comment that
        // explains it. A source-text assertion that a comment can satisfy is not
        // an assertion. The `text:` prefix is what makes this one discriminate.
        assert(panel.indexOf("text: '" + STEERED_BADGE + "'") !== -1,
            `4.1 the panel badges a steered decision "${STEERED_BADGE}" -- asserted as the `
            + 'rendered `text:` value, so prose mentioning the string cannot satisfy it');
        assert(panel.indexOf(RETIRED_BADGE) === -1,
            '4.2 the badge no longer reads the bare "steered" -- the user clicked a button '
            + 'that said No, so their security history must not report a word they never chose');
        assert(STEERED_BADGE.indexOf(DENIED_BADGE) === 0,
            `4.3 the two refusal badges are ONE FAMILY: "${STEERED_BADGE}" opens with `
            + `"${DENIED_BADGE}", so a reader scanning the column sees both as refusals`);
        assert(STEERED_BADGE !== DENIED_BADGE,
            '4.4 ... and they are still DISTINCT: one refused, the other refused and added '
            + 'direction. Collapsing them would erase which decision the user actually made');
        // The COUPLING assertion this file exists for, restated for the copy pass:
        // the badge lost its dash in the SAME change as the button, and gained the
        // same plural. Half a rename here is a vocabulary split, which is the exact
        // failure this suite was written to catch.
        assert(panel.indexOf(RETIRED_DASH_BADGE) === -1,
            `4.5 the dash-carried badge is GONE -- asserted as the \`text:\` literal, so the `
            + 'comment above the map that explains the history cannot satisfy it');
        assert(panel.indexOf("'denied': { text: '" + DENIED_BADGE + "'") !== -1,
            `4.6 the PLAIN refusal badge is untouched at exactly "${DENIED_BADGE}" -- the copy `
            + 'pass moved the steer badge only; a plain deny is still a plain deny');
        assert(BUTTON_LABEL.toLowerCase().indexOf('instructions') !== -1
            && STEERED_BADGE.toLowerCase().indexOf('instructions') !== -1,
            '4.7 button and badge agree on the PLURAL "instructions" -- the user types one '
            + 'box of direction, and both surfaces must name it the same way');
    }

    // --- 5 -------------------------------------------------------------------
    // The badges are now PREFIX-RELATED, which makes substring matching unsafe
    // on this column forever. Anything asserting containment of "denied" now
    // matches BOTH members and false-passes. The panel's own comparison must
    // therefore be exact -- and so must every future smoke assertion.
    console.log('\n5. prefix-relatedness is handled by EXACT lookup, never containment');
    {
        assert(panel.indexOf("_OUTCOME_BADGES[outcome]") !== -1,
            '5.1 the panel resolves a badge by EXACT key lookup on the outcome token, not by '
            + 'substring test -- "denied" is now a prefix of another badge, so any '
            + 'includes()/indexOf() check on this column would match both and false-pass');
        assert(panel.indexOf("'denied':") !== -1 && panel.indexOf("'steered':") !== -1,
            '5.2 both refusal outcomes are still keyed by their own SERVER token, so the '
            + 'display rename cannot desynchronize the lookup from what the server emits');
    }

    // --- 6 -------------------------------------------------------------------
    // PART A -- the remember-modifier's persistent hint.
    //
    // WHAT IT FIXES. "Remember: [This session] [For project]" reads as
    // remembering the DECISION. It remembers the LOCATION. In Ask First the only
    // visible effect is calmer wording on the next card; in an auto mode it is
    // the difference between the agent stopping at a reach card and proceeding
    // without one. A row whose consequence changes that much by mode cannot
    // leave the consequence unstated.
    //
    // The RENDER (present on every card variant that shows the row, wired by
    // aria-describedby) is asserted behaviorally in
    // tests/test_approval_card_modifier.js group 12 -- it drives the real
    // component through a DOM shim, which is the only instrument that can prove
    // "on every variant". THIS group pins the exact WORDS.
    console.log('\n6. the modifier row states its own consequence (the hint line)');
    {
        assert(card.indexOf('>' + HINT_TEXT + '<') !== -1,
            '6.1 the card RENDERS the hint text exactly -- asserted as the text node between '
            + 'the tags, so the prose above the row cannot satisfy it');
        assert(card.indexOf('title="' + HINT_FOOTNOTES + '"') !== -1,
            '6.2 the two footnotes ride a title tooltip, verbatim (the A3 review and the '
            + 'session-grant lifetime -- context, not load-bearing content)');
        assert(HINT_TEXT.indexOf(EM_DASH) === -1
            && HINT_TEXT.indexOf('–') === -1
            && HINT_TEXT.split('. ').length === 3,
            '6.3 the hint is THREE period-separated sentences and carries no dash of any '
            + 'kind -- new copy on this surface must not reintroduce the defect being swept');
        assert(card.indexOf('aria-describedby="${cardId}-modifier-hint"') !== -1,
            '6.4 the row is associated with the hint via aria-describedby, so the '
            + 'consequence is SPOKEN with the group and not only shown beside it');
        assert(card.indexOf('id="${cardId}-modifier-hint"') !== -1,
            '6.5 ... and the hint carries that per-card id (two open cards must not share '
            + 'one describedby target)');
    }

    // --- 7 -------------------------------------------------------------------
    // THE SWEEP. The durable half of the 2026-07-26 pass. See the file header
    // for why it iterates rather than enumerating.
    console.log('\n7. NO user-facing string on this surface carries an em dash (the sweep)');
    {
        const cardLits = extractStringLiterals(card);
        const panelLits = extractStringLiterals(panel);
        const cardBad = dashOffenders(card);
        const panelBad = dashOffenders(panel);

        // Anti-vacuity, first: a scanner that returned nothing would pass every
        // assertion below while sweeping nothing at all.
        assert(cardLits.length > 40 && panelLits.length > 30,
            `7.1 the scanner actually reads both components (card ${cardLits.length} literals, `
            + `panel ${panelLits.length}) -- a blind scanner would sweep nothing and pass`);
        // 7.1b: the floor above catches a scanner that read NOTHING. It cannot catch
        // one that read PART of the file: a desync halfway through still returns well
        // over the floor and passes, silently leaving everything past the break
        // unswept. Anchoring on a literal near each file's END converts "the scanner
        // read something" into "the scanner reached the bottom".
        assert(cardLits.some((s) => s.indexOf('Failed -- try again') !== -1),
            '7.1b the card scan reaches the END of the file (a partial desync would clear '
            + 'the 7.1 floor and still leave the tail unswept)');
        assert(panelLits.some((s) => s.indexOf('DOMContentLoaded') !== -1),
            '7.1b the panel scan reaches the END of the file (same partial-desync guard)');

        assert(cardBad.length === 0,
            '7.2 no string literal in rebuild-approval-card.js contains an em dash'
            + (cardBad.length ? ` -- OFFENDERS: ${JSON.stringify(cardBad)}` : ''));
        assert(panelBad.length === 0,
            '7.3 no string literal in audit-history-panel.js contains an em dash'
            + (panelBad.length ? ` -- OFFENDERS: ${JSON.stringify(panelBad)}` : ''));

        // COVERAGE, asserted rather than assumed. Each of these lives in a
        // DIFFERENT construct -- a template-literal text chunk (the hint), an
        // object-literal value (the recommendation label and the badge), a bare
        // const (the pointer) -- so together they prove the scanner reaches
        // every shape a new user-facing string could arrive in. Without this,
        // mutation proof (c) could not distinguish "the sweep saw the new string
        // and rejected it" from "the sweep never looked there".
        const swept = (lits, s) => lits.some((x) => x.indexOf(s) !== -1);
        assert(swept(cardLits, HINT_TEXT),
            '7.4a the sweep sees TEMPLATE-LITERAL text (the hint line lives in the card '
            + 'markup template, which is where every button label lives too)');
        assert(swept(cardLits, REC_ALLOW) && swept(cardLits, MANAGE_POINTER),
            '7.4b ... and object-literal values (a recommendation label) plus bare consts '
            + '(the Grants pointer)');
        assert(swept(panelLits, BADGE_APPROVED_ONCE) && swept(panelLits, PANEL_UNRESOLVED),
            '7.4c ... and the panel\'s badge map values plus its empty-state copy');

        // The scope boundary, asserted so it cannot drift into "no em dash
        // anywhere in the file". Both components KEEP dashed prose in comments
        // on purpose: a provenance note reading "it was X" is unreadable with
        // the X removed. The sweep targets rendered text, and this is the
        // assertion that says so out loud.
        assert(!swept(cardLits, 'Copy pass 2026-07-25: was'),
            '7.5 COMMENT prose is NOT swept -- the card keeps its dashed provenance note, '
            + 'and a sweep that flagged it would force the history to be deleted to go green');

        // 7.6 -- THE SIBLING SURFACE (added 2026-07-31, before the copy that needs it).
        // Same rule, same scanner, two more files. The Settings Security tab is where
        // the user reads consequence copy OUTSIDE the approval card, and e2-s1's R4
        // round is about to write a large volume of new strings into it. Both files
        // measured ZERO em dashes when this was added: the guard goes green on a clean
        // surface, so any dash that appears from here belongs to the copy that
        // introduced it and reddens unambiguously. Adding it AFTER R4 would have meant
        // auditing the new copy by eye -- which is the manual enumeration this group
        // exists to replace.
        const secTabLits = extractStringLiterals(secTab);
        const secAlertLits = extractStringLiterals(secAlert);

        assert(secTabLits.length > 40 && secAlertLits.length > 20,
            `7.6a the scanner actually reads both settings components (tab ${secTabLits.length} `
            + `literals, alert ${secAlertLits.length}) -- a blind scanner would sweep nothing `
            + 'and pass');

        // Same partial-desync guard as 7.1b: anchor on a literal near each file's END,
        // so "read something" becomes "reached the bottom".
        assert(secTabLits.some((s) => s.indexOf('settings-tab-content') !== -1),
            '7.6b the security-tab scan reaches the END of the file');
        assert(secAlertLits.some((s) => s.indexOf('DOMContentLoaded') !== -1),
            '7.6b the security-alert scan reaches the END of the file');

        const secTabBad = secTabLits.filter((s) => s.indexOf(EM_DASH) !== -1);
        const secAlertBad = secAlertLits.filter((s) => s.indexOf(EM_DASH) !== -1);
        assert(secTabBad.length === 0,
            '7.6c no string literal in settings-tabs/security-tab.js contains an em dash'
            + (secTabBad.length ? ` -- OFFENDERS: ${JSON.stringify(secTabBad)}` : ''));
        assert(secAlertBad.length === 0,
            '7.6d no string literal in settings-tabs/security-alert.js contains an em dash'
            + (secAlertBad.length ? ` -- OFFENDERS: ${JSON.stringify(secAlertBad)}` : ''));
    }

    // --- 8 -------------------------------------------------------------------
    // The eight rewordings, each at its own site, each asserted as a CODE
    // LITERAL. Group 7 proves no dash survives; this group proves the
    // REPLACEMENTS are the agreed words rather than any dash-free text.
    console.log('\n8. the eight swept strings read as the agreed sentences');
    {
        assert(card.indexOf("label: '" + REC_ALLOW + "'") !== -1,
            `8.1 the allow recommendation reads "${REC_ALLOW}"`);
        assert(card.indexOf("label: '" + REC_CARD + "'") !== -1,
            `8.2 the card recommendation reads "${REC_CARD}" -- the sibling of the string `
            + 'the product owner misread, and the reason this slice widened');
        assert(card.indexOf("label: '" + REC_REFUSE + "'") !== -1,
            `8.3 the refuse recommendation reads "${REC_REFUSE}"`);
        assert(card.indexOf("_MANAGE_POINTER = '" + MANAGE_POINTER + "'") !== -1,
            `8.4 the Grants pointer reads "${MANAGE_POINTER}" -- capitalised and terminated `
            + 'because it is CONCATENATED after the scope confirmation, and the joined line '
            + 'has to parse as two sentences (the joined result is pinned in '
            + 'tests/test_approval_card_modifier.js group 10)');
        assert(card.indexOf("text: '" + DENY_NOTE + "'") !== -1,
            `8.5 the deny dismissal note reads "${DENY_NOTE}"`);
        assert(card.indexOf("text: '" + RC_ACCEPT_NOTE + "'") !== -1,
            `8.6 the Reviewer's-Choice accept note reads "${RC_ACCEPT_NOTE}"`);
        assert(panel.indexOf("UNRESOLVED_COPY = '" + PANEL_UNRESOLVED + "'") !== -1,
            `8.7 the panel's unresolved empty state reads "${PANEL_UNRESOLVED}"`);
        assert(panel.indexOf("text: '" + BADGE_APPROVED_ONCE + "'") !== -1,
            `8.8 the accepted:once badge reads "${BADGE_APPROVED_ONCE}"`);

        // Every retired dashed form, absent as a code literal. Redundant with
        // group 7 by construction -- and kept anyway, because group 7 proves a
        // PROPERTY while these name the exact eight strings, so a future reader
        // grepping for one of them lands on the reason it went.
        RETIRED_DASHED.forEach(([literal, what], k) => {
            const src = literal.indexOf('UNRESOLVED_COPY') === 0 || literal.indexOf("'approved") !== -1
                ? panel : card;
            assert(src.indexOf(literal) === -1,
                `8.9.${k + 1} ${what} no longer carries its dashed form`);
        });

        // The two badges that are still PREFIX-RELATED after the sweep. Removing
        // the dash from 'approved — once' made `approved` a strict prefix of a
        // SECOND badge (it already was of 'approved + session'), so the
        // exact-match rule the corpus states for this column is now load-bearing
        // in one more place, not fewer.
        assert(BADGE_APPROVED_ONCE.indexOf('approved') === 0
            && BADGE_APPROVED_ONCE !== 'approved',
            '8.10 the once badge still opens with "approved" and is still DISTINCT from the '
            + 'plain one -- an includes("approved") check now matches three badges, so the '
            + 'exact-text rule holds harder after the sweep than before it');
    }

    console.log(`\n${_passed} passed, ${_failed} failed`);
    process.exit(_failed > 0 ? 1 : 0);
}

try {
    run();
} catch (err) {
    console.log(`  FAIL  (harness) uncaught: ${err && err.stack ? err.stack : err}`);
    console.log(`\n${_passed} passed, ${_failed + 1} failed`);
    process.exit(1);
}
