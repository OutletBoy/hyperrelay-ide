/**
 * tool-card-title.js -- what a command card says (liveout part a, A3-A5).
 *
 * Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/tool-result-card.md ("Command titles").
 *
 * The shell tools (bash, powershell) take a one-line `description` the model writes:
 * what the command does and why. This module turns it into the card's title words --
 * "Running: <label> -- 2m 14s", "Ran: <label> -- 14s", "Failed: <label>", "Stopped:
 * <label>" -- keeps the elapsed time ticking while the command runs, draws the command
 * row (the first 120 characters, "show all" for the rest), and gives the approval card
 * its "The model says: <label>" line.
 *
 * THE LABEL IS THE MODEL'S CLAIM, NEVER THE COMMAND. It is shown beside the command,
 * never instead of it: the card's command row and the approval card's payload still
 * carry the real command, and on the approval card the command is always whole. The
 * label reaches the page only through textContent and setAttribute -- never as markup.
 *
 * Loaded by js/app.js before tool-result-card.js; both cards reach it through
 * window.ToolCardTitle and draw today's card when it is absent.
 */

const LABELLED_TOOLS = new Set(['bash', 'powershell']);
const LABEL_LIMIT = 120;             // characters of label on one line; the whole label is in the tooltip
const HEADLINE_LIMIT = 80;           // no label: the command's first line, cut here
const COMMAND_PREVIEW_LIMIT = 120;   // the command row shows this much before "show all"
const TICK_MS = 1000;
// The words tools/stoppable.py command_result opens a person's Stop with (both of its
// Stop messages); tests/test_liveout_a.py test_lo_fix_stopped_prefix_is_the_servers_words
// reads both and fails if this ever stops being their prefix.
const STOPPED_PREFIX = 'Stopped by the person';
const VERBS = { running: 'Running', ran: 'Ran', failed: 'Failed', stopped: 'Stopped' };
const CMD_LABEL_CLS = 'shrink-0 text-[9px] font-mono uppercase tracking-widest px-1.5 py-0.5 rounded bg-white/8 text-zinc-400 border border-white/5';
const CMD_ROW_CLS = 'trc-param-row trc-cmd-row mt-2 px-3 py-1.5 rounded-md bg-black/30 border border-white/5 flex items-start gap-2 min-w-0 transition-colors duration-150 hover:bg-black/40 hover:border-white/10';
const CMD_TEXT_CLS = 'text-zinc-200 font-mono text-[11px]';

function isLabelledTool(toolName) {
    return LABELLED_TOOLS.has(String(toolName == null ? '' : toolName).toLowerCase().trim());
}

// A control character, or a mark that changes how the rest of the line reads (bidi
// embeddings, overrides, isolates): dropped, so a label can never reorder what it sits beside.
function isHiddenMark(cp) {
    return cp < 0x20 || cp === 0x7F || (cp >= 0x80 && cp < 0xA0) || cp === 0x061C
        || cp === 0x200E || cp === 0x200F || (cp >= 0x202A && cp <= 0x202E)
        || (cp >= 0x2066 && cp <= 0x2069);
}

function oneLine(raw) {
    const spaced = String(raw).replace(/\s+/g, ' ');
    const kept = Array.from(spaced).filter((ch) => !isHiddenMark(ch.codePointAt(0))).join('');
    return kept.replace(/ {2,}/g, ' ').trim();
}

// Cut by characters (code points), so an emoji is never split in two.
function cutTo(text, limit) {
    const chars = Array.from(text);
    return chars.length <= limit ? text : chars.slice(0, limit - 3).join('') + '...';
}

// The model's label as one clean line: {text (at most 120), full} -- or null when it is
// not a string, or is empty once spaces and hidden marks are gone (treated as missing).
function cleanLabel(raw) {
    if (typeof raw !== 'string') return null;
    const full = oneLine(raw);
    return full ? { text: cutTo(full, LABEL_LIMIT), full } : null;
}

function commandOf(toolInput) {
    if (!toolInput || typeof toolInput !== 'object') return '';
    if (typeof toolInput.command === 'string') return toolInput.command;
    return typeof toolInput.cmd === 'string' ? toolInput.cmd : '';
}

// No label: the command's first non-blank line, cut at 80.
function headline(command) {
    const first = String(command).split(/\r\n|\r|\n/).find((line) => line.trim() !== '') || '';
    const full = oneLine(first);
    return full ? { text: cutTo(full, HEADLINE_LIMIT), full } : null;
}

function titleState(state, isError, content) {
    if (state === 'loading') return 'running';
    if (!isError && state !== 'failed') return 'ran';
    return String(content == null ? '' : content).startsWith(STOPPED_PREFIX) ? 'stopped' : 'failed';
}

const isTime = (v) => typeof v === 'number' && Number.isFinite(v);

// "14s", "2m 14s", "40m 3s", "1h 2m". Never negative: a clock moved backwards reads 0s.
function elapsedWords(ms) {
    const total = isTime(ms) && ms > 0 ? Math.floor(ms / 1000) : 0;
    if (total < 60) return total + 's';
    if (total < 3600) return Math.floor(total / 60) + 'm ' + (total % 60) + 's';
    return Math.floor(total / 3600) + 'h ' + Math.floor((total % 3600) / 60) + 'm';
}

function pageDocument() {
    return typeof document !== 'undefined' ? document : null;
}

/**
 * The title for a shell card, or null for any other tool (it keeps today's title).
 * spec: {toolName, toolInput, state, isError, content, startedAt, durationMs, accentClass}.
 * A running card shows its elapsed time only when it knows when it started (a card
 * remounted after a reload does not, so it says "Running" alone).
 *
 * The title is BUILT AS ELEMENTS: the words go in with textContent and the whole label
 * with setAttribute, and the page's own serializer writes the markup the card string
 * carries -- the label never passes through a hand-written escape or an innerHTML write.
 * No document (no page to draw on) -> null, and the card draws today's title.
 */
function renderTitleHtml(spec, _esc, doc = pageDocument()) {
    if (!spec || !isLabelledTool(spec.toolName)) return null;
    if (!doc || typeof doc.createElement !== 'function') return null;
    const input = spec.toolInput && typeof spec.toolInput === 'object' ? spec.toolInput : {};
    const name = String(spec.toolName);
    const subject = cleanLabel(input.description) || headline(commandOf(input)) || { text: name, full: name };
    const st = titleState(spec.state, spec.isError, spec.content);
    let time = null;
    if (st === 'running' && isTime(spec.startedAt)) time = elapsedWords(Date.now() - spec.startedAt);
    if (st !== 'running' && isTime(spec.durationMs)) time = elapsedWords(spec.durationMs);
    const wrap = doc.createElement('span');
    wrap.className = 'trc-cmd-title-wrap min-w-0';
    wrap.setAttribute('data-testid', 'trc-cmd-title');
    wrap.setAttribute('data-trc-title-state', st);
    wrap.setAttribute('title', subject.full);
    const words = doc.createElement('span');
    words.className = 'trc-cmd-title trc-name text-sm font-semibold tracking-tight ' + (spec.accentClass || '');
    words.textContent = VERBS[st] + ': ' + subject.text;
    wrap.appendChild(words);
    if (time !== null) {
        const elapsed = doc.createElement('span');
        elapsed.className = 'trc-elapsed';
        elapsed.setAttribute('data-trc-elapsed', '');
        elapsed.textContent = ' -- ' + time;
        wrap.appendChild(elapsed);
    }
    const html = wrap.outerHTML;
    return typeof html === 'string' && html !== '' ? html : null;
}

/**
 * The CMD row of a shell card: the whole command when it is 120 characters or less;
 * otherwise the first 120 and a native "show all" disclosure that opens the whole
 * command in place (it wraps; it never widens the card). An empty command says so.
 */
function renderCommandRowHtml(toolName, toolInput, esc) {
    const command = commandOf(toolInput);
    const chars = Array.from(command);
    let value;
    if (command.trim() === '') {
        value = '<span class="trc-param-wrap trc-cmd-empty text-zinc-500 italic text-[11px]">(empty command)</span>';
    } else if (chars.length <= COMMAND_PREVIEW_LIMIT) {
        value = `<span class="trc-param-wrap ${CMD_TEXT_CLS}">${esc(command)}</span>`;
    } else {
        const short = chars.slice(0, COMMAND_PREVIEW_LIMIT).join('') + '...';
        value = `<details class="trc-cmd-more" data-testid="trc-cmd-more">`
            + `<summary class="trc-cmd-summary"><span class="trc-cmd-short trc-param-wrap ${CMD_TEXT_CLS}">${esc(short)}</span>`
            + '<span class="trc-cmd-toggle trc-cmd-show">show all</span><span class="trc-cmd-toggle trc-cmd-hide">show less</span></summary>'
            + `<span class="trc-cmd-full ${CMD_TEXT_CLS}">${esc(command)}</span></details>`;
    }
    return `<div class="${CMD_ROW_CLS}" data-param-tool="${esc(toolName || '')}"><span class="${CMD_LABEL_CLS}">CMD</span>${value}</div>`;
}

// The status chip agrees with the title on a person's Stop.
function statusLabel(toolName, state, isError, content, fallback) {
    return isLabelledTool(toolName) && titleState(state, isError, content) === 'stopped' ? 'Stopped' : fallback;
}

// ---------------------------------------------------------------- the running timer

function stopElapsedTicker(card) {
    if (!card || card.__trcTicker === undefined) return;
    clearInterval(card.__trcTicker);
    delete card.__trcTicker;
}

// Ticks the card's elapsed time once a second; lets go of the card when it leaves the page.
function startElapsedTicker(card, startedAt) {
    if (!card || !isTime(startedAt)) return;
    stopElapsedTicker(card);
    card.__trcStartedAt = startedAt;
    card.__trcTicker = setInterval(() => {
        const el = card.isConnected === false ? null : card.querySelector('[data-trc-elapsed]');
        if (!el) { stopElapsedTicker(card); return; }
        el.textContent = ' -- ' + elapsedWords(Date.now() - startedAt);
    }, TICK_MS);
}

// At the result: stop the clock and hand back how long the command ran (or undefined
// when its card never knew its start). A card resolved twice keeps its first duration.
function finishElapsed(card) {
    if (!card) return undefined;
    stopElapsedTicker(card);
    if (isTime(card.__trcDurationMs)) return card.__trcDurationMs;
    return isTime(card.__trcStartedAt) ? Math.max(0, Date.now() - card.__trcStartedAt) : undefined;
}

// A call's card mounts when the model asks for it, which can be well before it runs: an
// approval card first waits on the person. While it waits the clock is held (no time is
// shown, so the wait is never counted as run time); a Yes from this page restarts it at 0.
// A card answered elsewhere (another device) stays held: "Running" alone, never a wrong time.
function findCommandCard(doc, toolUseId) {
    if (!doc || typeof doc.querySelectorAll !== 'function' || !toolUseId) return null;
    const id = String(toolUseId);
    return Array.from(doc.querySelectorAll('.trc-card')).find((c) => c.getAttribute('data-tool-use-id') === id) || null;
}

function holdForApproval(doc, toolUseId) {
    const card = findCommandCard(doc, toolUseId);
    if (!card) return;
    stopElapsedTicker(card);
    delete card.__trcStartedAt;
    const el = card.querySelector('[data-trc-elapsed]');
    if (el) el.textContent = '';
}

function resumeAfterApproval(doc, toolUseId) {
    const card = findCommandCard(doc, toolUseId);
    if (!card || card.getAttribute('data-state') !== 'loading') return;
    const el = card.querySelector('[data-trc-elapsed]');
    if (!el) return;                          // a card that never had a clock gets none now
    el.textContent = ' -- ' + elapsedWords(0);
    startElapsedTicker(card, Date.now());
}

// ---------------------------------------------------------------- the approval card (A5)

// "The model says: <label>" for a shell command's approval card, built with textContent.
// No label (or another tool) -> null, and the card is today's.
function renderModelSaysEl(toolName, toolInput, doc) {
    if (!doc || !isLabelledTool(toolName)) return null;
    const label = cleanLabel(toolInput && typeof toolInput === 'object' ? toolInput.description : null);
    if (!label) return null;
    const el = doc.createElement('div');
    el.className = 'rac-model-says';
    el.setAttribute('data-testid', 'rac-model-says');
    el.setAttribute('title', label.full);
    el.textContent = 'The model says: ' + label.text;
    return el;
}

const ToolCardTitle = {
    isLabelledTool, cleanLabel, elapsedWords, titleState, renderTitleHtml, renderCommandRowHtml,
    statusLabel, startElapsedTicker, stopElapsedTicker, finishElapsed, renderModelSaysEl,
    holdForApproval, resumeAfterApproval,
};

export { ToolCardTitle };

if (typeof window !== 'undefined') window.ToolCardTitle = ToolCardTitle;
