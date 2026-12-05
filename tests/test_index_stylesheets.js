/*
 * Regression (LA report 2026-09-18 ~1:3x PM: "desktop app is broken").
 * The pf3-lane1 merge REPLACED the styles/main.css link with settings.css
 * instead of adding it, and the whole IDE rendered unstyled. The main
 * stylesheet and every component stylesheet index.html links must exist
 * on disk, and main.css must be linked exactly once.
 *
 * Run: node --test tests/test_index_stylesheets.js
 */
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const index = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf-8');

test('index.html links styles/main.css exactly once', () => {
    const hits = index.match(/<link[^>]+href="styles\/main\.css"/g) || [];
    assert.equal(hits.length, 1, 'styles/main.css must be linked exactly once; found ' + hits.length);
});

test('every stylesheet index.html links exists on disk', () => {
    const re = /<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"/g;
    const missing = [];
    let m;
    while ((m = re.exec(index)) !== null) {
        const href = m[1];
        if (/^https?:/.test(href)) continue;
        if (!fs.existsSync(path.join(ROOT, href))) missing.push(href);
    }
    assert.deepEqual(missing, [], 'stylesheets linked but missing on disk: ' + missing.join(', '));
});
