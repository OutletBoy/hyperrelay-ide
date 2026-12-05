'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const HOST = fs.readFileSync(
    path.join(ROOT, 'js', 'components', 'phone-dash-host.js'),
    'utf-8'
);

test('phone-dash-host.js exposes setSrc', () => {
    assert.match(HOST, /setSrc/);
});

test('phone-dash-host.js appends embed=sheet inside setSrc', () => {
    assert.match(HOST, /embed=sheet/);
});

test('phone-dash-host.js names the missing-url sentence host', () => {
    assert.match(HOST, /hr-dash-missing/);
});

test('phone-dash-host.js has no hover-only affordance', () => {
    assert.doesNotMatch(HOST, /:hover/);
});

test('paint does not innerHTML the body unless data-sheet is dashboard', () => {
    const paint = (HOST.split('function paint')[1] || '').split('function setSrc')[0];
    const guard = paint.indexOf("data-sheet");
    const html = paint.indexOf('innerHTML');
    assert.ok(guard !== -1 && html !== -1 && guard < html,
        'paint() wipes #hr-sheet-body before checking data-sheet; that delete is the Settings sheet');
});
