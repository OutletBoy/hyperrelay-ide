// tests/test_composer_enter_send_guard.js
//
// LA-reported 2026-07-24: "when I revert and the text auto-fills the composer,
// hitting Enter acts like Ctrl+Enter -- it inserts a line break instead of
// sending." Long-standing, intermittent-looking.
//
// ROOT CAUSE (verified at source): js/components/composer-input.js's Enter
// handler bailed out early when it believed the @-mention dropdown was open,
// and it decided that from the INLINE style:
//
//     if (suggestions && suggestions.style.display !== 'none') return;   // <- BUG
//
// But #file-suggestions is hidden by the STYLESHEET (styles/components.css:45-46
// `#file-suggestions { display: none; position: fixed; }`) and carries NO inline
// style until at-autocomplete.js's hideSuggestions() first runs. On a fresh page
// `.style.display` is '' -- and '' !== 'none' is TRUE -- so the guard returned
// WITHOUT calling preventDefault(), and Enter fell through to contenteditable's
// default newline. Typing masks the bug (the input handler runs hideSuggestions,
// which stamps the inline style); a revert autofill is PROGRAMMATIC
// (setComposerTextWithAtMentions -> innerHTML) and fires no input event, so the
// stale '' survives -- which is why the failure looked revert-specific.
//
// WHY THIS TEST IS STATIC (Tier B, honest about its limits): the defect lives in
// the difference between inline and COMPUTED style. A computed style requires a
// real CSS engine; the repo's headless DOM shims have none, so a behavioural test
// here would either pass vacuously or test a reimplementation of the guard rather
// than the guard itself. This file therefore pins the SOURCE INVARIANT that
// distinguishes fixed from broken, and the live behaviour is covered by the
// LA's in-app verification (revert -> autofill -> Enter sends).
//
// Run: node tests/test_composer_enter_send_guard.js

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

const ROOT = path.join(__dirname, '..');
const composerSrc = fs.readFileSync(
    path.join(ROOT, 'js', 'components', 'composer-input.js'), 'utf-8'
);
const componentsCss = fs.readFileSync(
    path.join(ROOT, 'styles', 'components.css'), 'utf-8'
);

// The Enter handler block: from the keydown listener to the sendMessage call.
const enterBlock = (() => {
    const start = composerSrc.indexOf("if (e.key === 'Enter'");
    const end = composerSrc.indexOf('window.sendMessage()', start);
    return start >= 0 && end > start ? composerSrc.slice(start, end) : '';
})();

console.log('Group 1: the Enter-send guard reads REAL visibility');
{
    assert(enterBlock.length > 0, '1.0 (sanity) located the Enter handler block');

    // THE REGRESSION TRIPWIRE. Reverting to the inline-style check reintroduces
    // the exact reported bug, because the element is stylesheet-hidden.
    assert(
        !/suggestions\s*&&\s*suggestions\.style\.display\s*!==\s*'none'/.test(enterBlock),
        '1.1 guard does NOT decide visibility from the INLINE style (the reported bug)'
    );
    assert(
        /getComputedStyle\(\s*suggestions\s*\)\.display\s*!==\s*'none'/.test(enterBlock),
        '1.2 guard uses getComputedStyle (sees the stylesheet default AND an inline block)'
    );

    // offsetParent would be null for this box even when it IS visible, because
    // the same CSS rule makes it position:fixed -- using it would break
    // Enter-to-select inside the dropdown.
    assert(
        !/suggestions[\s\S]{0,40}offsetParent/.test(enterBlock),
        '1.3 guard does NOT use offsetParent (box is position:fixed -> always null)'
    );

    // The send path must still be reachable: preventDefault before sendMessage.
    assert(
        /e\.preventDefault\(\)/.test(enterBlock),
        '1.4 the send path still calls preventDefault before sending'
    );
}

console.log('\nGroup 2: the CSS premise this guard depends on still holds');
{
    // If #file-suggestions ever stops being stylesheet-hidden / position:fixed,
    // the reasoning above changes and this guard must be re-derived.
    const rule = (() => {
        const i = componentsCss.indexOf('#file-suggestions');
        return i >= 0 ? componentsCss.slice(i, componentsCss.indexOf('}', i)) : '';
    })();
    assert(rule.length > 0, '2.0 (sanity) located the #file-suggestions rule');
    assert(
        /display:\s*none/.test(rule),
        '2.1 #file-suggestions is hidden by the STYLESHEET (why inline-style checks fail)'
    );
    assert(
        /position:\s*fixed/.test(rule),
        '2.2 #file-suggestions is position:fixed (why offsetParent is not a visibility test)'
    );
}

console.log(`\n${_passed} passed, ${_failed} failed`);
process.exit(_failed > 0 ? 1 : 0);
