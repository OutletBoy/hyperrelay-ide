/*
 * readaloud-2: pure splitter -- sentences, pauses, toggle grid.
 *
 * Plan amendments 2026-09-18 ~12:5x PM and ~1:0x PM.
 * Run: node --test tests/test_read_aloud_split.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const SPLIT_PATH = path.join(ROOT, 'js', 'components', 'read-aloud-split.js');

const SAMPLE = [
    'First paragraph sentence.',
    '',
    '## A heading',
    '',
    '- apples',
    '- oranges',
    '',
    'Here is `inline` code.',
    '',
    '```',
    'a',
    'b',
    'c',
    '```',
    '',
    'Trailing **markdown** leftover.',
].join('\n');

function loadSplit() {
    const src = fs.readFileSync(SPLIT_PATH, 'utf-8');
    const sandbox = { window: {}, console };
    const fn = new Function('window', src + '\nreturn window.ReadAloudSplit;');
    return fn(sandbox.window) || sandbox.window.ReadAloudSplit;
}

test('read-aloud-split.js exists as a pure splitter module', () => {
    assert.ok(fs.existsSync(SPLIT_PATH),
        'js/components/read-aloud-split.js is missing; chunked speech has no splitter');
    const index = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf-8');
    const splitAt = index.indexOf('js/components/read-aloud-split.js');
    const raAt = index.indexOf('js/components/read-aloud.js');
    assert.ok(splitAt !== -1, 'index.html never loads read-aloud-split.js');
    assert.ok(raAt !== -1 && splitAt < raAt,
        'read-aloud-split.js must load before read-aloud.js');
});

test('splitter: paragraph, heading, list, inline code, code block, trailing markdown', () => {
    const split = loadSplit();
    assert.equal(typeof split.splitSpokenChunks, 'function',
        'ReadAloudSplit.splitSpokenChunks is missing');
    assert.equal(split.PAUSE_PARAGRAPH, 350, 'paragraph pause is not 350ms');
    assert.equal(split.PAUSE_HEADING, 500, 'heading pause is not 500ms');
    const chunks = split.splitSpokenChunks(SAMPLE);
    const texts = chunks.map((c) => c.text);
    const pauses = chunks.map((c) => c.pauseAfterMs);

    assert.ok(texts[0] && /First paragraph sentence/.test(texts[0]),
        'first paragraph sentence missing; got ' + JSON.stringify(texts));
    assert.equal(pauses[0], 350, 'paragraph break did not queue a 350ms pause');

    const headingAt = texts.findIndex((t) => /^A heading[.!?]$/.test(t));
    assert.ok(headingAt !== -1, 'heading was not its own utterance; got ' + JSON.stringify(texts));
    assert.equal(pauses[headingAt], 500, 'heading pause is not 500ms');

    const applesAt = texts.findIndex((t) => /^apples[.!?]$/.test(t));
    const orangesAt = texts.findIndex((t) => /^oranges[.!?]$/.test(t));
    assert.ok(applesAt !== -1 && orangesAt !== -1,
        'list items were not one utterance each; got ' + JSON.stringify(texts));
    assert.equal(pauses[applesAt], 350, 'list-item pause is not 350ms');
    assert.equal(pauses[orangesAt], 350, 'second list-item pause is not 350ms');
    assert.ok(applesAt < orangesAt, 'list items were queued out of order');

    const inlineAt = texts.findIndex((t) => /Here is inline code/.test(t));
    assert.ok(inlineAt !== -1, 'inline code was not read as its text; got ' + JSON.stringify(texts));
    assert.equal(/`/.test(texts[inlineAt]), false, 'inline-code backticks were spoken');
    assert.notEqual(pauses[inlineAt] === 500, true, 'inline code added a heading pause');

    const codeAt = texts.findIndex((t) => /code block, 3 lines/.test(t));
    assert.ok(codeAt !== -1, 'fenced code was not replaced by the spoken phrase');
    assert.equal(/[\n]a[\n]|`a`/.test(texts.join(' ')), false, 'code was read line by line');

    const trailing = texts.find((t) => /Trailing/.test(t));
    assert.ok(trailing, 'trailing paragraph dropped');
    assert.equal(/\*/.test(trailing), false, 'trailing markdown asterisks were spoken');
    assert.equal(/#/.test(texts.join(' ')), false, 'pound signs were spoken');

    chunks.forEach((c, i) => {
        assert.match(c.text, /[.!?]$/,
            'utterance ' + i + ' does not end in . ? or !: ' + JSON.stringify(c.text));
    });
});

test('queue: N utterances in order with the correct pause values', () => {
    const split = loadSplit();
    const chunks = split.splitSpokenChunks(SAMPLE);
    assert.ok(chunks.length >= 6, 'expected at least paragraph+heading+2 list+inline+code; got ' + chunks.length);
    const expected = [];
    chunks.forEach((c) => {
        expected.push({ text: c.text, pauseAfterMs: c.pauseAfterMs });
    });
    const heading = expected.find((c) => /^A heading[.!?]$/.test(c.text));
    const para = expected.find((c) => /First paragraph sentence/.test(c.text));
    const apples = expected.find((c) => /^apples[.!?]$/.test(c.text));
    assert.equal(para.pauseAfterMs, 350);
    assert.equal(heading.pauseAfterMs, 500);
    assert.equal(apples.pauseAfterMs, 350);
    const order = expected.map((c) => c.text);
    const first = order.findIndex((t) => /First paragraph/.test(t));
    const head = order.findIndex((t) => /^A heading/.test(t));
    const list = order.findIndex((t) => /^apples/.test(t));
    const inline = order.findIndex((t) => /inline code/.test(t));
    const fence = order.findIndex((t) => /code block, 3 lines/.test(t));
    assert.ok(first < head && head < list && list < inline && inline < fence,
        'utterances were not in reading order: ' + JSON.stringify(order));
});

test('queue pause assertion fails when pause values are zeroed (negative control)', () => {
    const split = loadSplit();
    const chunks = split.splitSpokenChunks(SAMPLE);
    const pauses = chunks.map((c) => c.pauseAfterMs);
    const expectedParagraph = pauses.find((p, i) => /First paragraph/.test(chunks[i].text));
    const expectedHeading = pauses.find((p, i) => /^A heading/.test(chunks[i].text));
    assert.equal(expectedParagraph, 350, 'paragraph pause operand missing');
    assert.equal(expectedHeading, 500, 'heading pause operand missing');
    const zeroed = pauses.map(() => 0);
    let failed = false;
    try {
        assert.deepEqual(zeroed, pauses);
    } catch (_err) {
        failed = true;
    }
    assert.equal(failed, true,
        'zeroed pause values still matched; the queue test is counting utterances, not checking pauses');
    assert.equal(split.PAUSE_PARAGRAPH === 0, false, 'PAUSE_PARAGRAPH collapsed to 0');
    assert.equal(split.PAUSE_HEADING === 0, false, 'PAUSE_HEADING collapsed to 0');
});

test('splitter toggle grid: thinking on/off x tools on/off', () => {
    const split = loadSplit();
    const thinking = 'secret chain of thought';
    const tools = [{
        name: 'search',
        input: 'query about cats',
        result: 'found three pages\nsecond line ignored',
    }];
    const reply = 'The sky is blue.';

    function run(includeThinking, includeTools) {
        return split.splitSpokenChunks({
            reply,
            thinking,
            tools,
            includeThinking,
            includeTools,
        }).map((c) => c.text).join(' ');
    }

    const offOff = run(false, false);
    assert.match(offOff, /The sky is blue/, 'reply dropped with both toggles off');
    assert.equal(/secret chain of thought/.test(offOff), false, 'thinking leaked with toggle off');
    assert.equal(/search/.test(offOff), false, 'tool card leaked with toggle off');
    assert.equal(/query about cats/.test(offOff), false, 'tool input leaked with toggle off');

    const onOff = run(true, false);
    assert.match(onOff, /^Thinking:/, 'thinking-on text did not start with Thinking:');
    assert.match(onOff, /secret chain of thought/, 'thinking text omitted with toggle on');
    assert.match(onOff, /The sky is blue/, 'reply dropped when thinking was included');
    assert.equal(/query about cats/.test(onOff), false, 'tools leaked when only thinking was on');

    const offOn = run(false, true);
    assert.equal(/secret chain of thought/.test(offOn), false, 'thinking leaked when only tools were on');
    assert.match(offOn, /The sky is blue/, 'reply dropped when tools were on');
    assert.match(offOn, /search/i, 'tool name omitted');
    assert.match(offOn, /input:/, 'tool card missing input:');
    assert.match(offOn, /query about cats/, 'tool input summary omitted');
    assert.match(offOn, /result:/, 'tool card missing result:');
    assert.match(offOn, /found three pages/, 'tool result first line omitted');
    assert.equal(/second line ignored/.test(offOn), false, 'tool result was not capped to the first line');

    const onOn = run(true, true);
    assert.match(onOn, /^Thinking:/, 'both-on text did not start with Thinking:');
    assert.match(onOn, /secret chain of thought/, 'thinking omitted with both on');
    assert.match(onOn, /The sky is blue/, 'reply omitted with both on');
    assert.match(onOn, /search/i, 'tool omitted with both on');

    const long = split.splitSpokenChunks({
        reply: 'Hi.',
        tools: [{
            name: 'x',
            input: 'i'.repeat(120),
            result: 'r'.repeat(120),
        }],
        includeTools: true,
    });
    const toolChunk = long.find((c) => /input:/.test(c.text));
    assert.ok(toolChunk, 'long tool card produced no utterance');
    assert.ok(toolChunk.text.length <= 200,
        'tool card exceeded 200 chars: ' + toolChunk.text.length);
});
