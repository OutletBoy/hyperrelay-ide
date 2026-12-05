// tests/test_app_latest_turn_shortcut.js
//
// Sprint 12 Wave 2 Task 2-5 -- Tier B static-text tripwire for the
// js/app.js wiring of the chat-panel-header latest-turn shortcut.
//
// js/app.js carries 30+ ES6 imports and is NOT loadable via the eval-strip
// harness (see feedback_test_harness_reachability.md). The wiring
// assertions are therefore Tier B static-text tripwires; the behavioral
// coverage of the handler + mount logic itself is Tier A in
// tests/test_message_action_handlers.js.
//
// Run: node tests/test_app_latest_turn_shortcut.js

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

console.log('Group 1: imports landed for the latest-turn shortcut');

assert(/import\s*\{[^}]*\bhandleLatestTurnRevert\b[^}]*\}\s*from\s*['"]\.\/features\/time-travel\/index\.js['"]/.test(appSrc),
    '1.1 handleLatestTurnRevert imported from ./features/time-travel/index.js');
assert(/import\s*\{[^}]*\bmountLatestTurnShortcut\b[^}]*\}\s*from\s*['"]\.\/features\/time-travel\/index\.js['"]/.test(appSrc),
    '1.2 mountLatestTurnShortcut imported from the same barrel');

console.log('\nGroup 2: mount invocation at app boot');

assert(/mountLatestTurnShortcut\s*\(/.test(appSrc),
    '2.1 source invokes mountLatestTurnShortcut at app boot');

// The mount call MUST receive chatHistoryEl, state, and handleLatestTurnRevert.
// Match a flexible options-bag shape so a re-ordering of fields does not
// trip the tripwire while a missing field would.
const mountBlock = appSrc.match(/mountLatestTurnShortcut\s*\(\s*\{[\s\S]*?\}\s*\)/);
assert(mountBlock !== null,
    '2.2 mountLatestTurnShortcut called with an options bag');
if (mountBlock) {
    assert(/chatHistoryEl/.test(mountBlock[0]),
        '2.3 mount call includes chatHistoryEl');
    assert(/\bstate\b/.test(mountBlock[0]),
        '2.4 mount call includes state (for streaming-state visibility gate)');
    assert(/handleLatestTurnRevert/.test(mountBlock[0]),
        '2.5 mount call includes handleLatestTurnRevert');
}

console.log('\nGroup 3: barrel re-exports the new symbols');

const barrelPath = path.join(__dirname, '..', 'js', 'features', 'time-travel', 'index.js');
const barrelSrc = fs.readFileSync(barrelPath, 'utf-8');
assert(/export\s*\{[^}]*\bhandleLatestTurnRevert\b/.test(barrelSrc),
    '3.1 barrel re-exports handleLatestTurnRevert');
assert(/export\s*\{[^}]*\bmountLatestTurnShortcut\b/.test(barrelSrc),
    '3.2 barrel re-exports mountLatestTurnShortcut');
assert(/from\s*['"]\.\/message-action-handlers\.js['"]/.test(barrelSrc),
    '3.3 barrel sources the exports from ./message-action-handlers.js');

console.log('\nGroup 4: app.js wiring block is locatable + ASCII-clean');

// The wiring lives inside the chatHistoryEl branch alongside the Sprint 12
// Wave 2 Task 2-4 affordance handle. Confirm the marker comment is present.
assert(/Sprint 12 Wave 2 Task 2-5/.test(appSrc),
    '4.1 wiring block marked with Sprint 12 Wave 2 Task 2-5 comment');

// Forbidden surfaces remain untouched: no edits to streaming/* facade,
// no new imports from sealed Wave 1B territory.
assert(/from\s*['"]\.\/features\/streaming\/stream-controller\.js['"]/.test(appSrc),
    '4.2 stream-controller import retained verbatim (Wave 1B sealed)');

// The slice's added-glue block (the actual mount-call block, locatable by
// the const shortcutHandle assignment that the wiring writes into the
// chatHistoryEl branch) must not introduce non-ASCII chars. We anchor on
// the assignment line itself rather than the broader marker comment to
// avoid sweeping in pre-existing legacy non-ASCII in app.js.
const sliceBlockMatch = appSrc.match(
    /const\s+shortcutHandle\s*=\s*mountLatestTurnShortcut\s*\(\s*\{[\s\S]*?\}\s*\);[\s\S]*?_latestTurnShortcutHandle\s*=\s*shortcutHandle;/
);
assert(sliceBlockMatch !== null,
    '4.3 slice wiring block is locatable by mountLatestTurnShortcut assignment');
const sliceNonAscii = sliceBlockMatch
    ? (sliceBlockMatch[0].match(/[^\x00-\x7F]/g) || [])
    : [];
assert(sliceNonAscii.length === 0,
    `4.4 slice block introduces zero non-ASCII chars (found ${sliceNonAscii.length})`);

console.log('\nGroup 5: self ASCII purity');

const selfBytes = fs.readFileSync(__filename);
let firstNonAscii = -1;
for (let i = 0; i < selfBytes.length; i += 1) {
    if (selfBytes[i] > 0x7F) { firstNonAscii = i; break; }
}
assert(firstNonAscii === -1,
    `5.1 test file is ASCII-only (first non-ASCII byte at offset ${firstNonAscii})`);

console.log(`\n${_passed} passed, ${_failed} failed`);
if (_failed > 0) process.exit(1);
