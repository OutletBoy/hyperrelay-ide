// tests/test_app_msg_affordance_observer.js
//
// Sprint 12.5 Wave 2 Slice 2D-2 -- Tier B static-text tripwire for the
// per-message affordance wiring in js/app.js (which delegates to the
// ./components/message-affordances.js helper) plus Tier A behavioral
// coverage of the helper module's MutationObserver setup.
//
// Renamed from test_app_user_msg_observer.js (Sprint 12 Wave 2 Task 4
// origin) to track the helper rename: registerUserMessageAffordances ->
// registerMessageAffordances; user-message-affordances.js ->
// message-affordances.js.
//
// js/app.js carries 30+ ES6 import statements and is NOT loadable via the
// eval-strip harness used elsewhere (see feedback_test_harness_reachability.md);
// the wiring assertions are therefore Tier B static-text tripwires.
//
// Run: node tests/test_app_msg_affordance_observer.js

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

const appPath = path.join(__dirname, '..', 'js', 'app.js');
const appSrc = fs.readFileSync(appPath, 'utf-8');

console.log('Group 1: imports landed for the affordance pill set');

// 1.1 MessageActionMenu import tripwire removed at Sprint 12.7 C4b (MAM retired;
//     parallel to C3b's 1.2 MessageEditPencil tripwire removal at 664a2de).
assert(/import\s*\{\s*MessageCopyClipboard\s*\}\s*from\s*['"]\.\/components\/message-copy-clipboard\.js['"]/.test(appSrc),
    '1.3 MessageCopyClipboard import from ./components/message-copy-clipboard.js');
assert(/import\s*\{\s*MessageRegenerateTrigger\s*\}\s*from\s*['"]\.\/components\/message-regenerate-trigger\.js['"]/.test(appSrc),
    '1.4 MessageRegenerateTrigger import from ./components/message-regenerate-trigger.js');
assert(/import\s*\{\s*revertService\s*\}\s*from\s*['"]\.\/services\/revert_service\.js['"]/.test(appSrc),
    '1.5 revertService singleton import from ./services/revert_service.js');

console.log('\nGroup 2: helper-module wiring is registered against #chat-history');

assert(/document\.getElementById\(['"]chat-history['"]\)/.test(appSrc),
    '2.1 source resolves the chat container via getElementById(chat-history)');
assert(/import\s*\{\s*registerMessageAffordances\s*\}\s*from\s*['"]\.\/components\/message-affordances\.js['"]/.test(appSrc),
    '2.2 source imports registerMessageAffordances from the helper module');
assert(/registerMessageAffordances\s*\(/.test(appSrc),
    '2.3 source invokes registerMessageAffordances at app boot');
assert(!/registerUserMessageAffordances/.test(appSrc),
    '2.4 source does NOT reference the legacy registerUserMessageAffordances symbol');

console.log('\nGroup 3: helper invocation passes all four pill classes + service');

// 3.1 MessageActionMenu arg tripwire removed at Sprint 12.7 C4b (MAM retired;
//     parallel to C3b's 3.2 MessageEditPencil tripwire removal at 664a2de).
assert(/MessageCopyClipboard\b[\s,}]/.test(appSrc),
    '3.3 MessageCopyClipboard is passed to the helper');
assert(/MessageRegenerateTrigger\b[\s,}]/.test(appSrc),
    '3.4 MessageRegenerateTrigger is passed to the helper');
assert(/revertService\b[\s,}]/.test(appSrc),
    '3.5 revertService singleton is passed to the helper');

console.log('\nGroup 4: helper module itself wires the MutationObserver correctly');

const helperPath = path.join(__dirname, '..', 'js', 'components', 'message-affordances.js');
const helperSrc = fs.readFileSync(helperPath, 'utf-8');
assert(/new\s+(?:window\.)?MutationObserver\s*\(/.test(helperSrc),
    '4.1 helper instantiates a MutationObserver');
assert(/\.observe\s*\([^)]*\{\s*childList:\s*true,\s*subtree:\s*true\s*\}\s*\)/.test(helperSrc),
    '4.2 helper observes with childList:true + subtree:true');
// 4.3 MessageActionMenu.attach tripwire removed at Sprint 12.7 C4b (MAM retired;
//     parallel to C3b's 4.4 MessageEditPencil tripwire removal at 664a2de).
assert(/MessageCopyClipboard\.attach\s*\(/.test(helperSrc),
    '4.5 helper calls MessageCopyClipboard.attach');
assert(/MessageRegenerateTrigger\.attach\s*\(/.test(helperSrc),
    '4.6 helper calls MessageRegenerateTrigger.attach');
assert(/'user-msg'|"user-msg"/.test(helperSrc),
    '4.7 helper matches on the user-msg class hook');
assert(/'ai-msg'|"ai-msg"/.test(helperSrc),
    '4.8 helper matches on the ai-msg class hook');
assert(/removedNodes/.test(helperSrc),
    '4.9 helper inspects removedNodes for cleanup detach');
assert(/\.detach\s*\(\s*\)/.test(helperSrc),
    '4.10 helper calls .detach() on removed bubbles');

console.log('\nGroup 5: forbidden-territory protection');

// The pencil + menu MUST attach via the observer in app.js -- not via a
// direct edit to any sealed render-site. Confirm app.js does NOT attempt
// to import or reference the sealed forbidden modules at the top level.
assert(/from\s*['"]\.\/features\/streaming\/stream-controller['"]/.test(appSrc) ||
       /from\s*['"]\.\/features\/streaming\/stream-controller\.js['"]/.test(appSrc),
    '5.1 stream-controller import retained verbatim (Wave 1B sealed)');

// Pre-existing imports of history-poller / external-stream / poll-history
// are intentionally untouched -- this test does NOT assert their absence
// because the slice does not modify them.

console.log('\nGroup 6: app.js ASCII purity (touched file)');

// The pre-existing app.js carries non-ASCII characters in legacy code
// regions (relay arrows, status icons). The Section 11 ASCII purity gate
// applies tree-wide; legacy non-ASCII is grandfathered until a dedicated
// sweep. This test asserts only that THIS slice's additions did not
// introduce NEW non-ASCII characters in the wiring block.
const wiringBlockMatch = appSrc.match(/Sprint 12\.5 Wave 2 Slice 2D-2[\s\S]+?_userMsgAffordanceHandle\s*=\s*affordanceHandle;[\s\S]*?\}/);
assert(wiringBlockMatch !== null,
    '6.1 wiring block is locatable by Sprint 12.5 Wave 2 Slice 2D-2 marker');
const wiringBlockNonAscii = wiringBlockMatch
    ? (wiringBlockMatch[0].match(/[^\x00-\x7F]/g) || [])
    : [];
assert(wiringBlockNonAscii.length === 0,
    `6.2 wiring block introduces zero non-ASCII chars (found ${wiringBlockNonAscii.length})`);
// Helper module ASCII purity is binding (file authored in this slice).
const helperNonAscii = helperSrc.match(/[^\x00-\x7F]/g);
assert(helperNonAscii === null,
    `6.3 helper module is ASCII-only (found ${helperNonAscii ? helperNonAscii.length : 0} non-ASCII chars)`);

console.log('\nGroup 7: self ASCII purity');

const selfBytes = fs.readFileSync(__filename);
let firstNonAscii = -1;
for (let i = 0; i < selfBytes.length; i += 1) {
    if (selfBytes[i] > 0x7F) { firstNonAscii = i; break; }
}
assert(firstNonAscii === -1,
    `7.1 test file is ASCII-only (first non-ASCII byte at offset ${firstNonAscii})`);

console.log(`\n${_passed} passed, ${_failed} failed`);
if (_failed > 0) process.exit(1);
