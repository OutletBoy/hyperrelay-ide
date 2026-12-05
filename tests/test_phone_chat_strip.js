/*
 * pf4 phonelayout-chats -- source checks a browser cannot make.
 *
 * Run: node --test tests/test_phone_chat_strip.js
 *
 * The CDP suite (tests/test_ide_phone_chats.py) measures the strip at 390x844.
 * This file guards the registration contract: a new module that is not in
 * index.html is an orphan, and an orphan is an automatic failure.
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const read = (...parts) => fs.readFileSync(path.join(ROOT, ...parts), 'utf-8');
const stripPath = path.join(ROOT, 'js', 'components', 'phone-chat-strip.js');

const INDEX_HTML = read('index.html');
const SHELL_JS = read('js', 'components', 'phone-shell.js');


test('phone-chat-strip.js is registered after phone-shell.js', () => {
    const shellAt = INDEX_HTML.indexOf('js/components/phone-shell.js');
    const stripAt = INDEX_HTML.indexOf('js/components/phone-chat-strip.js');
    assert.notStrictEqual(shellAt, -1, 'phone-shell.js dropped out of index.html');
    assert.notStrictEqual(stripAt, -1, 'phone-chat-strip.js is an orphan -- not in index.html');
    assert.ok(stripAt > shellAt, 'the strip must boot after PhoneShell exists');
    assert.ok(fs.existsSync(stripPath), 'phone-chat-strip.js is missing from disk');
});


test('the strip publishes window.PhoneChatStrip, reads the existing chat list, and never sniffs UA', () => {
    assert.ok(fs.existsSync(stripPath), 'phone-chat-strip.js is missing from disk');
    const src = fs.readFileSync(stripPath, 'utf-8');
    assert.ok(/window\.PhoneChatStrip\s*=/.test(src));
    assert.ok(/window\.availableChats/.test(src),
        'the strip invented a chat list instead of reading window.availableChats');
    const code = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    assert.ok(!/navigator\.(userAgent|userAgentData|platform|vendor)/.test(code),
        'phone-chat-strip.js reads the user agent. Detection is the viewport.');
});


test('the shell asks the strip to mount', () => {
    assert.ok(/PhoneChatStrip/.test(SHELL_JS),
        'phone-shell.js never mounts the strip, so the strip is unreachable');
});


test('the strip new-chat button calls the existing createNewChat', () => {
    assert.ok(fs.existsSync(stripPath), 'phone-chat-strip.js is missing from disk');
    const src = fs.readFileSync(stripPath, 'utf-8');
    assert.ok(/hr-chat-strip-new/.test(src), 'the new-chat control is not in the strip');
    assert.ok(/window\.createNewChat/.test(src),
        'the strip invented a create path instead of calling window.createNewChat');
});


test('the strip marks the current chat on the chip', () => {
    assert.ok(fs.existsSync(stripPath), 'phone-chat-strip.js is missing from disk');
    const src = fs.readFileSync(stripPath, 'utf-8');
    assert.ok(/aria-current/.test(src), 'the current chat is not marked in the strip');
    assert.ok(/window\.currentChat/.test(src),
        'the strip does not read window.currentChat to mark the current chip');
});


test('the strip switches by calling the existing switchChat', () => {
    assert.ok(fs.existsSync(stripPath), 'phone-chat-strip.js is missing from disk');
    const src = fs.readFileSync(stripPath, 'utf-8');
    assert.ok(/window\.switchChat/.test(src),
        'the strip does not call window.switchChat -- a visual-only selection');
});
