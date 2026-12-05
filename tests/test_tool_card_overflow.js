/**
 * Tool Result Card -- Param-Row Overflow Tripwire
 *
 * 2026-07-22 bounded bug fix (CLAUDE.md sec-4.7.5): long PATH / CMD / URL
 * values in the in-chat tool cards rendered on one unwrapped line that ran
 * off the right edge of the chat pane (LA screenshot: a `file_read` card
 * whose absolute Windows path overflowed the card and the chat column).
 *
 * Root cause: the param-row value spans carried `shrink-0` (flex children
 * that refuse to shrink) with no container-relative bound, so `truncate`
 * (nowrap + overflow-hidden + ellipsis) never engaged -- the span painted at
 * full intrinsic width past the card edge. The dirname additionally carried
 * a fixed `max-w-[120px]` pixel cap (banned: width-robust means container-
 * relative, never tuned to one pane width).
 *
 * The fix contract this tripwire pins (each assertion names the mutation it
 * kills -- reintroducing that mutation must flip the assertion red):
 *   PATH rows  -> `.trc-path-value` clamp wrapper (flex:1, min-width:0,
 *                 overflow:hidden) holding `.trc-path-dir` (LEADING ellipsis
 *                 via direction:rtl so the filename END stays visible) +
 *                 `.trc-path-base` (max-width:100% last-resort clamp).
 *                 Full path recoverable via row `title` + data-trc-path.
 *   CMD/URL/.. -> `.trc-param-wrap` (overflow-wrap:anywhere, max-width:100%,
 *                 min-width:0) so free text wraps inside the card.
 *   Output pre -> overflow-wrap:anywhere on .trc-output/.trc-preview/.trc-full
 *                 so a long unbroken token in tool output cannot widen the card.
 *
 * No DOM-shim layout measure is feasible (the Node shim has no layout
 * engine), so per the dispatch this file static-pins the load-bearing CSS
 * properties + rendered-markup class contract instead.
 *
 * Run: node tests/test_tool_card_overflow.js
 */

const fs = require('fs');
const path = require('path');

// ============================================================================
// Minimal environment -- the module only needs `window` to exist to attach
// its surface; no DOM layout is exercised (string-level assertions only).
// ============================================================================

global.window = {
    matchMedia() { return { matches: false, addEventListener() {}, removeEventListener() {} }; }
};
global.document = undefined; // installTrcPathChipDelegation no-ops without document

// Load the module under test (same eval pattern as tests/test_tool_result_card.js).
const modulePath = path.join(__dirname, '..', 'js', 'components', 'tool-result-card.js');
const moduleSrc = fs.readFileSync(modulePath, 'utf-8');
let cjsSrc = moduleSrc.replace(/^export\s+(function|const|let|var|class)\s+/gm, '$1 ');
cjsSrc = cjsSrc.replace(/^export\s*\{[\s\S]*?\}\s*;?\s*$/gm, '');
eval(cjsSrc);
const Renderer = global.window.ToolResultCardRenderer;

// The scoped stylesheet (static-pin surface).
const cssPath = path.join(__dirname, '..', 'js', 'components', 'tool-result-card.css');
const cssText = fs.readFileSync(cssPath, 'utf-8');

// ============================================================================
// Test runner (house idiom)
// ============================================================================

let passed = 0;
let failed = 0;
const failures = [];

function assert(condition, message) {
    if (condition) {
        passed++;
        process.stdout.write(`  ok ${message}\n`);
    } else {
        failed++;
        failures.push(message);
        process.stdout.write(`  FAIL ${message}\n`);
    }
}

function group(name) {
    process.stdout.write(`\n-- ${name} --\n`);
}

// Extract the body of a top-level CSS rule by selector. Returns '' when the
// selector is absent (assertions on '' then fail loudly).
function cssRuleBody(selector) {
    const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const m = cssText.match(new RegExp(esc + '\\s*\\{([^}]*)\\}'));
    return m ? m[1] : '';
}

// ============================================================================
// Fixtures
// ============================================================================

// 200+-char deep absolute Windows path (the symptom class). Basename kept
// realistic; dirname carries the length.
const DEEP_DIR = 'C:\\Users\\user\\OneDrive\\Desktop\\Pin-pals\\HyperRelay\\docs\\implementation-plans\\reference material\\SPRINTS\\sprint-12-wave-3-extended\\deeply\\nested\\fixture\\directory\\for\\overflow\\tripwire\\coverage';
const DEEP_PATH = DEEP_DIR + '\\tool-card-overflow-regression-fixture.md';

const LONG_CMD = 'python -m pytest tests/ -k "' + 'x'.repeat(180) + '" -v --maxfail=1';

function renderPathCard(p) {
    return Renderer.renderToolResultCardHtml({
        toolUseId: 'tu_ovf_path',
        toolName: 'file_read',
        toolInput: { path: p },
        content: 'ok',
        isError: false,
        state: 'complete'
    });
}

// ============================================================================
// Group 1 -- PATH row markup contract (the screenshot defect)
// ============================================================================

group('1. PATH row clamp markup (200+-char Windows path)');
{
    assert(DEEP_PATH.length >= 200,
        '1.0 sanity: fixture path is 200+ chars (' + DEEP_PATH.length + ')');

    const html = renderPathCard(DEEP_PATH);

    // KILLS: removing the clamp wrapper (value spans revert to bare flex
    // children of the row -> intrinsic width -> overflow returns).
    assert(html.indexOf('trc-path-value') !== -1,
        '1.1 PATH row carries the .trc-path-value clamp wrapper');

    // KILLS: dropping the per-segment classes the scoped CSS clamps target
    // (unstyled spans have no ellipsis/min-width behavior).
    assert(html.indexOf('trc-path-dir') !== -1 && html.indexOf('trc-path-base') !== -1,
        '1.2 PATH row carries .trc-path-dir + .trc-path-base segment classes');

    // KILLS: reintroducing the fixed-pixel dirname cap (width tuned to one
    // pane width instead of container-relative).
    assert(html.indexOf('max-w-[120px]') === -1,
        '1.3 fixed-pixel max-w-[120px] cap is gone from the render');

    // KILLS: reintroducing shrink-0 on the value segments (the root cause --
    // a flex child that refuses to shrink can never be clamped). The exact
    // legacy class combos are unique to the old param-row value spans.
    assert(html.indexOf('shrink-0 truncate max-w-[120px]') === -1
        && html.indexOf('text-[11px] shrink-0 truncate"') === -1,
        '1.4 legacy shrink-0 truncate value-span combos are gone');

    // KILLS: dropping the full-path tooltip recovery affordance. The title
    // must carry the FULL path (attr-escaped; backslashes need no escaping).
    assert(html.indexOf('title="' + DEEP_PATH + '"') !== -1,
        '1.5 row title attribute carries the full untruncated path');

    // KILLS: breaking the click-open chip payload while restyling.
    assert(html.indexOf('data-trc-path="' + DEEP_PATH + '"') !== -1
        && html.indexOf('data-trc-path-chip') !== -1
        && html.indexOf('data-testid="trc-path-chip"') !== -1
        && html.indexOf('role="button"') !== -1,
        '1.6 chip payload + interactive attributes survive the restyle');

    // KILLS: any JS truncation that drops the filename end (the informative
    // part). The full basename text must be present in the markup -- CSS,
    // not JS, owns the visual clipping.
    assert(html.indexOf('tool-card-overflow-regression-fixture.md') !== -1,
        '1.7 full basename text present in markup (end stays recoverable)');

    // KILLS: bidi-unsafe leading-ellipsis (direction:rtl without an LTR
    // isolate visually scrambles path segments). The dir text must sit in
    // an explicit LTR isolate.
    assert(/<bdi dir="ltr">/.test(html),
        '1.8 dirname text sits in a <bdi dir="ltr"> isolate inside the rtl clamp');
}

group('2. PATH row clamp markup (bare filename, no separator)');
{
    const html = renderPathCard('standalone-notes.md');

    // KILLS: fixing only the dirname branch and leaving the bare-filename
    // branch on the legacy unclamped span.
    assert(html.indexOf('trc-path-value') !== -1 && html.indexOf('trc-path-base') !== -1,
        '2.1 bare-filename PATH row uses the same clamp wrapper + base class');

    assert(html.indexOf('title="standalone-notes.md"') !== -1,
        '2.2 bare-filename row still carries the title recovery affordance');
}

// ============================================================================
// Group 3 -- non-PATH rows (CMD / PATTERN / QUERY / URL) wrap contract
// ============================================================================

group('3. Non-PATH param rows wrap instead of running off');
{
    const html = Renderer.renderToolResultCardHtml({
        toolUseId: 'tu_ovf_cmd',
        toolName: 'bash',
        toolInput: { command: LONG_CMD },
        content: 'ok',
        isError: false,
        state: 'complete'
    });

    // KILLS: regressing CMD/URL/free-text values to a nowrap single line
    // (the class the scoped CSS wraps with overflow-wrap:anywhere).
    assert(html.indexOf('trc-param-wrap') !== -1,
        '3.1 CMD value span carries the .trc-param-wrap wrapping class');

    // KILLS: reintroducing the legacy nowrap truncate on the value span.
    assert(html.indexOf('text-[11px] truncate min-w-0') === -1,
        '3.2 legacy nowrap truncate combo is gone from the CMD value span');

    // KILLS: removing the 120-char JS summary truncation (the chip is a
    // summary; existing suite Group 9.1 pins the ellipsis too).
    assert(html.indexOf('...') !== -1,
        '3.3 long CMD still JS-truncates to a summary with ellipsis');
}

// ============================================================================
// Group 4 -- scoped stylesheet static pins (the load-bearing properties)
// ============================================================================

group('4. Scoped CSS load-bearing properties (static pins)');
{
    const val = cssRuleBody('.trc-path-value');
    // KILLS: deleting the wrapper clamp -- without min-width:0 the flex item
    // regains intrinsic width and the card overflows again.
    assert(/min-width:\s*0/.test(val) && /overflow:\s*hidden/.test(val) && /flex:\s*1\s+1\s+auto/.test(val),
        '4.1 .trc-path-value pins min-width:0 + overflow:hidden + flex:1 1 auto');

    const dir = cssRuleBody('.trc-path-dir');
    // KILLS: removing the leading-ellipsis treatment -- trailing ellipsis
    // hides the filename end (the screenshot regression).
    assert(/direction:\s*rtl/.test(dir) && /text-overflow:\s*ellipsis/.test(dir)
        && /overflow:\s*hidden/.test(dir) && /white-space:\s*nowrap/.test(dir)
        && /min-width:\s*0/.test(dir),
        '4.2 .trc-path-dir pins direction:rtl leading-ellipsis clamp set');

    const base = cssRuleBody('.trc-path-base');
    // KILLS: unbounded basename -- a pathological long filename must clamp
    // at the row instead of painting past the card.
    assert(/max-width:\s*100%/.test(base) && /text-overflow:\s*ellipsis/.test(base)
        && /overflow:\s*hidden/.test(base),
        '4.3 .trc-path-base pins max-width:100% last-resort clamp');

    const wrap = cssRuleBody('.trc-param-wrap');
    // KILLS: unwrapped free-text values (commands/urls) at narrow pane widths.
    assert(/overflow-wrap:\s*anywhere/.test(wrap) && /max-width:\s*100%/.test(wrap)
        && /min-width:\s*0/.test(wrap),
        '4.4 .trc-param-wrap pins overflow-wrap:anywhere + max-width:100% + min-width:0');

    // KILLS: reintroducing any fixed-pixel width tuning inside the new
    // clamp rules (container-relative is the contract).
    assert(!/\d+px/.test(val) && !/\d+px/.test(dir) && !/\d+px/.test(base) && !/\d+px/.test(wrap),
        '4.5 no fixed-pixel widths inside the clamp rules');
}

group('5. Output blocks -- long unbroken tokens cannot widen the card');
{
    // KILLS: removing overflow-wrap from the shared output-block rule -- a
    // 200-char unbroken path token in tool OUTPUT would overflow because
    // pre-wrap breaks only at whitespace. Locator scans ALL rules for one
    // whose selector covers the three output blocks AND whose body carries
    // the property (a first-match regex would stop at the earlier shared
    // typography rule that also lists these selectors).
    const outputRuleHasWrap = Array.from(cssText.matchAll(/([^{}]+)\{([^}]*)\}/g))
        .some(([, sel, body]) =>
            sel.indexOf('.trc-output') !== -1
            && sel.indexOf('.trc-preview') !== -1
            && sel.indexOf('.trc-full') !== -1
            && /overflow-wrap:\s*anywhere/.test(body));
    assert(outputRuleHasWrap,
        '5.1 .trc-output/.trc-preview/.trc-full share overflow-wrap:anywhere');
}

// ============================================================================
// Summary
// ============================================================================

process.stdout.write(`\n=== tool-card overflow tripwire: ${passed} passed, ${failed} failed ===\n`);
if (failed > 0) {
    process.stdout.write('Failures:\n');
    failures.forEach(f => process.stdout.write(`  - ${f}\n`));
    process.exit(1);
}
process.exit(0);
