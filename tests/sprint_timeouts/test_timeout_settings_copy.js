// Copy discipline for the timeouts settings surface.
//
// THE RULE: no user-facing string on this surface may contain an em dash
// (U+2014). Not "no load-bearing dash": the CHARACTER, banned outright. A
// mechanical test cannot judge whether a given dash carries grammar, and an
// allowlist of safe dashes is a hole that grows with every well-argued
// exception. The precedent is the approval surface, where a copy pass removed
// one load-bearing dash and left eight siblings standing
// (tests/test_approval_steer_vocabulary.js group 7). This is a sibling surface
// and inherits the rule.
//
// WHY IT ITERATES. It does not enumerate strings. It extracts EVERY string
// literal from the component with a small scanner (single and double quotes plus
// template-literal text chunks, comments and regex literals skipped) and asserts
// the character is absent from all of them. A hand-listed sweep is exactly what
// the four failed enumerations in this repo were.
//
// The prose comments in the component deliberately KEEP any dashes they need:
// they are provenance, not product copy, and the scanner skips comments.
//
// Run: node tests/sprint_timeouts/test_timeout_settings_copy.js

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

const REPO = path.join(__dirname, '..', '..');
const COMPONENT = path.join(REPO, 'js', 'components', 'settings-tabs', 'tool-timeout-settings.js');
const SETTINGS_UI = path.join(REPO, 'js', 'components', 'settings-tabs', 'settings-ui.js');

// Written as an explicit escape, never as the glyph: this file's whole job is to
// detect that character, and a literal glyph here would be indistinguishable
// from the thing under test if this file's own encoding were ever mangled.
const EM_DASH = '—';

// ----------------------------------------------------------------------
// The scanner. Walks the source character by character, tracking whether it is
// inside a line comment, a block comment, or a string of each kind, and collects
// the text of every string literal. Template literals contribute their text
// chunks only; ${...} expressions are code, not copy.
// ----------------------------------------------------------------------

function extractStringLiterals(src) {
    const lits = [];
    let i = 0;
    const n = src.length;
    while (i < n) {
        const c = src[i];
        const next = src[i + 1];

        if (c === '/' && next === '/') {
            while (i < n && src[i] !== '\n') i += 1;
            continue;
        }
        if (c === '/' && next === '*') {
            i += 2;
            while (i < n && !(src[i] === '*' && src[i + 1] === '/')) i += 1;
            i += 2;
            continue;
        }
        if (c === "'" || c === '"') {
            const quote = c;
            i += 1;
            let buf = '';
            while (i < n && src[i] !== quote) {
                if (src[i] === '\\') { buf += src[i + 1] || ''; i += 2; continue; }
                if (src[i] === '\n') break;   // unterminated; bail out of this literal
                buf += src[i];
                i += 1;
            }
            i += 1;
            lits.push(buf);
            continue;
        }
        if (c === '`') {
            i += 1;
            let buf = '';
            while (i < n && src[i] !== '`') {
                if (src[i] === '\\') { buf += src[i + 1] || ''; i += 2; continue; }
                if (src[i] === '$' && src[i + 1] === '{') {
                    // skip the expression; it is code, and its braces may nest
                    let depth = 1;
                    i += 2;
                    while (i < n && depth > 0) {
                        if (src[i] === '{') depth += 1;
                        else if (src[i] === '}') depth -= 1;
                        i += 1;
                    }
                    continue;
                }
                buf += src[i];
                i += 1;
            }
            i += 1;
            lits.push(buf);
            continue;
        }
        i += 1;
    }
    return lits;
}

console.log('\nTIMEOUT SETTINGS COPY');

const componentSrc = fs.readFileSync(COMPONENT, 'utf8');
const settingsSrc = fs.readFileSync(SETTINGS_UI, 'utf8');
const componentLits = extractStringLiterals(componentSrc);

// -- anti-vacuity: prove the scanner actually read the file -----------------
// A scanner that returned nothing would pass every assertion below while
// sweeping nothing at all.
assert(componentLits.length > 40,
    `1.1 the scanner actually reads the component (${componentLits.length} literals). `
    + 'A blind scanner would sweep nothing and pass');

// 1.1b: the floor above catches a scanner that read NOTHING. It cannot catch one
// that read PART of the file: a desync halfway through still clears the floor and
// silently leaves everything past the break unswept. Anchoring on a literal near
// the file's END converts "the scanner read something" into "the scanner reached
// the bottom".
assert(componentLits.some((s) => s.indexOf('would rather wait than have it cut off') !== -1),
    '1.1b the scan reaches the END of the file (a partial desync would clear the '
    + '1.1 floor and still leave the tail unswept)');

// 1.1b-ii: the unbounded note must not claim that stopping the server ends a
// running command. It does not -- nothing kills spawned children, so the process
// is ORPHANED rather than terminated. A safety note that promises an escape the
// system does not perform is the revert-modal defect on a new surface.
assert(!componentLits.some((s) => /stop the server from the terminal/.test(s)),
    '1.1b-ii the note does NOT offer stopping the server as a way to end the run');
assert(componentLits.some((s) => s.indexOf('does not stop work already running') !== -1),
    '1.1b-iii ... and says plainly what stopping HyperRelay actually does');

// 1.1c: coverage of SHAPES. Without this, a new dashed string could land in a
// construct the scanner never looks at and the sweep would pass while blind to it.
assert(componentLits.some((s) => s === 'seconds'),
    '1.1c the sweep sees short single-quoted literals');
assert(componentLits.some((s) => s.indexOf('bg-black/20') !== -1),
    '1.1c the sweep sees class-name literals');
assert(componentLits.some((s) => s.indexOf('Using the default of') !== -1),
    '1.1c the sweep sees concatenated user-facing copy');

// -- the rule ---------------------------------------------------------------
const bad = componentLits.filter((s) => s.indexOf(EM_DASH) !== -1);
assert(bad.length === 0,
    '1.2 no string literal in tool-timeout-settings.js contains an em dash'
    + (bad.length ? ` -- OFFENDERS: ${JSON.stringify(bad)}` : ''));

// The section header and blurb this slice added to settings-ui.js live in a
// template literal of HTML rather than in the component, so they are checked at
// their own site. Only the block this slice added is in scope; the rest of that
// long-lived file is not this slice's copy to police.
const sectionStart = settingsSrc.indexOf('<i class="fa-solid fa-hourglass-half');
assert(sectionStart !== -1, '1.3 the Timeouts section is present in settings-ui.js');
const sectionEnd = settingsSrc.indexOf('tool-timeouts-mount', sectionStart);
assert(sectionEnd !== -1, '1.3b the Timeouts section carries its mount point');
const sectionText = settingsSrc.slice(sectionStart, sectionEnd);
assert(sectionText.indexOf(EM_DASH) === -1,
    '1.4 the Timeouts settings section contains no em dash');

// -- the surface renders what it claims to --------------------------------
assert(componentSrc.indexOf('window.ToolTimeoutSettings = ToolTimeoutSettings') !== -1,
    '2.1 the component registers itself on window so settings-ui can mount it');
assert(settingsSrc.indexOf("window.ToolTimeoutSettings") !== -1
    && settingsSrc.indexOf("getElementById('tool-timeouts-mount')") !== -1,
    '2.2 settings-ui mounts the component into the section it declared');

// The three intents are three separate posts. If "no limit" were ever reachable
// by writing a number into the seconds field, this is where that would show up.
assert(componentSrc.indexOf('no_limit: true') !== -1,
    '2.3 removing a limit posts its own explicit field');
assert(componentSrc.indexOf('reset: true') !== -1,
    '2.4 reset posts its own explicit field');
assert(!/seconds:\s*(0|-1|Infinity|Number\.MAX)/.test(componentSrc),
    '2.5 no magic sentinel value is ever posted as a duration');

console.log(`\n  ${_passed} passed, ${_failed} failed\n`);
process.exit(_failed === 0 ? 0 : 1);
