/*
 * The census behind tests/test_stopall_ui.js (stopall-e; fix round 1): every request in js/ whose route
 * resolves to one of the door's AI_ROUTES, in any written form, goes through stopController.aiFetch.
 *
 * Forms it resolves:
 *   - a quoted literal: '/api/send', "/api/external_ai", `/api/send?x=${y}`;
 *   - a base constant in a template or a concatenation: `${API_BASE}/send`, API_BASE + '/send' --
 *     any string constant declared in js/ whose value starts with /api, local or imported by name;
 *   - a route constant of the door module (REBUILD_CHAT, AI_ROUTES) passed to a raw request call:
 *     fetch(...), new EventSource(...), navigator.sendBeacon(...), xhr.open(method, ...);
 *   - (fix round 2) a route behind an origin: 'http://host/api/x', '//host/api/x',
 *     `${location.origin}/api/x` (any template prefix expression); and two plain literals joined,
 *     '/api/engine-rebuild' + '/chat' (across lines too).
 * The door call itself (aiFetch(<route>, ...), on one line or across lines) passes; comment lines pass.
 * What it cannot see: a route held in an object property, or built at run time from a variable that is
 * not a declared /api string constant (requestCensus lists those calls as form 'expression').
 *
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md
 */
'use strict';

const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');
const DOOR_FILE = 'js/features/streaming/stop-controller.js';

const IDENT = '[A-Za-z_$][\\w$]*';
const DECL = new RegExp('\\b(export\\s+)?(?:const|let|var)\\s+(' + IDENT + ')\\s*=\\s*([\'"`])(/api[^\'"`$\\\\]*)\\3', 'g');
const IMPORT = /\bimport\s*\{([^}]*)\}\s*from\s*['"]([^'"]+)['"]/g;
const IMPORT_NS = new RegExp('\\bimport\\s*\\*\\s*as\\s+(' + IDENT + ')\\s+from\\s*[\'"]([^\'"]+)[\'"]', 'g');
// A raw request call, up to its route argument (XMLHttpRequest.open: the argument after the method).
const RAW_CALL = '\\b(?:fetch|EventSource|sendBeacon)\\s*\\(|\\.open\\s*\\(\\s*([\'"`])[A-Za-z]+\\1\\s*,';
const DOOR_CALL = /\baiFetch\s*\(\s*$/;

const esc = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');
const lineAt = (text, index) => text.slice(0, index).split('\n').length;
const keepNewlines = (s) => s.replace(/[^\n]/g, '');
const usesName = (name, text) => new RegExp('(?<![\\w$.])' + esc(name) + '(?![\\w$])').test(text);
const routeRe = (route) => new RegExp('([\'"`])' + esc(route) + '(?=\\1|\\?|#|\\$\\{)', 'g');

function resolveSpec(file, spec) {
    return spec.startsWith('.') ? path.posix.normalize(path.posix.join(path.posix.dirname(file), spec)) : null;
}

/** name -> { value, exported } for every /api string constant a file declares. */
function declared(text) {
    const out = new Map();
    const re = new RegExp(DECL.source, 'g');
    let m;
    while ((m = re.exec(text))) out.set(m[2], { value: m[4], exported: !!m[1] });
    return out;
}

/** [{ local, imported, from }] for every named import of a file (`a`, `a as b`). */
function namedImports(file, text) {
    const out = [];
    const re = new RegExp(IMPORT.source, 'g');
    let m;
    while ((m = re.exec(text))) {
        const from = resolveSpec(file, m[2]);
        m[1].split(',').map((s) => s.trim()).filter(Boolean).forEach((one) => {
            const [imported, local] = one.split(/\s+as\s+/).map((s) => s.trim());
            out.push({ imported, local: local || imported, from });
        });
    }
    return out;
}

/** The door's exported route constants, name -> route: those whose value is an AI route, and AI_ROUTES. */
function doorConstants(doorText, routes) {
    const names = new Map([['AI_ROUTES', 'AI_ROUTES']]);
    declared(doorText).forEach((d, name) => { if (d.exported && routes.includes(d.value)) names.set(name, d.value); });
    return names;
}

/** The names a file uses for the door's route constants, name -> route (`REBUILD_CHAT`, `SC.REBUILD_CHAT`). */
function doorNamesIn(f, doorNames) {
    const names = new Map();
    namedImports(f.file, f.text).forEach((imp) => {
        if (imp.from === DOOR_FILE && doorNames.has(imp.imported)) names.set(imp.local, doorNames.get(imp.imported));
    });
    const re = new RegExp(IMPORT_NS.source, 'g');
    let m;
    while ((m = re.exec(f.text))) {
        if (resolveSpec(f.file, m[2]) === DOOR_FILE) doorNames.forEach((v, n) => names.set(m[1] + '.' + n, v));
    }
    return names;
}

/** The /api base constants a file can use, name -> value: the ones it imports by name from js/, and its own. */
function basesOf(f, exportsByFile) {
    const bases = new Map();
    namedImports(f.file, f.text).forEach((imp) => {
        const there = exportsByFile.get(imp.from);
        if (there && there.has(imp.imported)) bases.set(imp.local, there.get(imp.imported));
    });
    declared(f.text).forEach((d, name) => bases.set(name, d.value));
    return bases;
}

/**
 * *text* with every base constant written out: `${B}/x` -> /api/x inside the template, and B + '/x'
 * -> '/api/x'. Newlines a match spans are kept, so line numbers do not move.
 */
function resolveBases(text, bases) {
    let out = text;
    bases.forEach((value, name) => {
        const n = esc(name);
        out = out.replace(new RegExp('\\$\\{\\s*' + n + '\\s*\\}', 'g'), (m) => value + keepNewlines(m));
        out = out.replace(new RegExp('(?<![\\w$.])' + n + '(\\s*\\+\\s*)([\'"`])', 'g'),
            (m, gap, q) => keepNewlines(gap) + q + value);
        // B + path (a run-time tail): written out as '<value>' + path, so the open-head pass reads it.
        out = out.replace(new RegExp('(?<![\\w$.\'"`])' + n + '(?=\\s*\\+\\s*[^\\s\'"`])', 'g'), "'" + value + "'");
    });
    return out;
}

// fix2: two plain literals joined ('/api/x' + '/chat', across lines too), and a route behind an origin
// ('http://host/api/x', '//host/api/x', `${location.origin}/api/x`, `http://${host}:${port}/api/x`).
const LITERAL_PLUS_LITERAL = /(['"`])([^'"`\n\\$]*)\1(\s*\+\s*)(['"`])([^'"`\n\\$]*)\4/g;
const ORIGIN = /(['"`])(?:[A-Za-z][\w+.-]*:)?\/\/[^/'"`\s]*(?=\/api)/g;
const TEMPLATE_PREFIX = /`([^`]*?\})(?=\/api)/g;

/** 'a' + 'b' -> 'ab' until none is left. Newlines a match spans are kept, so line numbers do not move. */
function foldLiterals(text) {
    let out = text;
    let before;
    do {
        before = out;
        out = out.replace(new RegExp(LITERAL_PLUS_LITERAL.source, 'g'),
            (m, q, a, gap, _q, b) => q + a + b + q + keepNewlines(gap));
    } while (out !== before);
    return out;
}

/** A route behind an origin, written as the bare route ('/api/x'). */
function stripOrigins(text) {
    return text.replace(new RegExp(ORIGIN.source, 'g'), '$1')
        .replace(new RegExp(TEMPLATE_PREFIX.source, 'g'), (m, prefix) => '`' + keepNewlines(prefix));
}

/** *text* with every form the census reads written as a plain route literal. */
function normalize(text, bases) {
    return stripOrigins(foldLiterals(resolveBases(text, bases)));
}

/** The text of a call's first argument, starting at *from*: up to the first , or ) at depth 0. */
function firstArg(text, from) {
    let depth = 0;
    let quote = null;
    for (let i = from; i < text.length; i++) {
        const ch = text[i];
        if (quote) { if (ch === '\\') i++; else if (ch === quote) quote = null; continue; }
        if (ch === '\'' || ch === '"' || ch === '`') quote = ch;
        else if ('([{'.includes(ch)) depth++;
        else if (')]}'.includes(ch)) { if (depth === 0) return text.slice(from, i); depth--; }
        else if (ch === ',' && depth === 0) return text.slice(from, i);
    }
    return text.slice(from);
}

function isCommentLine(text, index) {
    const t = text.slice(text.lastIndexOf('\n', index - 1) + 1, index).trim();
    return t.startsWith('//') || t.startsWith('*') || t.startsWith('/*');
}

function prepare(files, routes, doorText) {
    const exportsByFile = new Map();
    files.forEach((f) => {
        const ex = new Map();
        declared(f.text).forEach((d, name) => { if (d.exported) ex.set(name, d.value); });
        exportsByFile.set(f.file, ex);
    });
    const doorNames = doorConstants(doorText, routes);
    return files.filter((f) => f.file !== DOOR_FILE).map((f) => {
        const bases = basesOf(f, exportsByFile);
        return { file: f.file, text: f.text, bases, resolved: normalize(f.text, bases), doorNames: doorNamesIn(f, doorNames) };
    });
}

const readDoor = () => fs.readFileSync(path.join(ROOT, DOOR_FILE), 'utf-8');

/**
 * Every AI call in *files* ([{ file, text }]) that does not go through the door, as
 * 'file:line <route>' (a route written in any resolved form) or 'file:line <NAME>' (a door route
 * constant passed to a raw request call). The door file itself is not scanned.
 */
function aiCallCensus(files, routes, doorText = readDoor()) {
    const found = [];
    prepare(files, routes, doorText).forEach((f) => {
        const hits = [];
        routes.forEach((route) => {
            const re = routeRe(route);
            let m;
            while ((m = re.exec(f.resolved))) {
                if (isCommentLine(f.resolved, m.index)) continue;
                if (DOOR_CALL.test(f.resolved.slice(Math.max(0, m.index - 200), m.index))) continue;
                hits.push([m.index, f.file + ':' + lineAt(f.resolved, m.index) + ' ' + route]);
            }
        });
        // The head of an AI route with the rest built at run time ('/api/' + kind, `${API_BASE}/${path}`):
        // the census cannot tell which route it makes, so it may be an AI one and must go through the door.
        const open = /(['"`])(\/api[^'"`$\n]*)(?:\$\{|\1\s*\+\s*(?!['"`]))/g;
        let o;
        while ((o = open.exec(f.resolved))) {
            const head = o[2];
            if (!routes.some((r) => r.startsWith(head) && r !== head)) continue;
            if (isCommentLine(f.resolved, o.index)) continue;
            if (DOOR_CALL.test(f.resolved.slice(Math.max(0, o.index - 200), o.index))) continue;
            hits.push([o.index, f.file + ':' + lineAt(f.resolved, o.index) + ' ' + head + '...']);
        }
        if (f.doorNames.size) {
            const re = new RegExp(RAW_CALL, 'g');
            let m;
            while ((m = re.exec(f.text))) {
                if (isCommentLine(f.text, m.index)) continue;
                const arg = firstArg(f.text, m.index + m[0].length);
                const name = [...f.doorNames.keys()].find((n) => usesName(n, arg));
                if (name) hits.push([m.index, f.file + ':' + lineAt(f.text, m.index) + ' ' + name]);
            }
        }
        hits.sort((a, b) => a[0] - b[0]).forEach((x) => found.push(x[1]));
    });
    return found;
}

/**
 * Every request call in *files* -- raw (fetch, EventSource, sendBeacon, xhr.open) and the door's
 * aiFetch -- with the form its route is written in and how the census reads it:
 *   form: literal | base-template | base-concat | origin | literal-concat | door-constant | expression
 *   kind: ai-door (through the door) | ai-outside-door | not-ai | unresolved (not a form it can read)
 */
function requestCensus(files, routes, doorText = readDoor()) {
    const out = [];
    const call = new RegExp('\\baiFetch\\s*\\(|' + RAW_CALL, 'g');
    prepare(files, routes, doorText).forEach((f) => {
        const names = [...f.bases.keys()];
        let m;
        call.lastIndex = 0;
        while ((m = call.exec(f.text))) {
            if (isCommentLine(f.text, m.index)) continue;
            const door = /^aiFetch/.test(m[0]);
            const raw = firstArg(f.text, m.index + m[0].length).trim();
            const doorName = [...f.doorNames.keys()].find((n) => usesName(n, raw));
            let form = 'expression';
            if (doorName) form = 'door-constant';
            else if (names.some((n) => new RegExp('\\$\\{\\s*' + esc(n) + '\\s*\\}').test(raw))) form = 'base-template';
            else if (names.some((n) => new RegExp('(?<![\\w$.])' + esc(n) + '\\s*\\+').test(raw))) form = 'base-concat';
            else if (new RegExp(ORIGIN.source).test(raw) || new RegExp(TEMPLATE_PREFIX.source).test(raw)) form = 'origin';
            else if (new RegExp(LITERAL_PLUS_LITERAL.source).test(raw)) form = 'literal-concat';
            else if (/^['"`]/.test(raw)) form = 'literal';
            const text = normalize(raw, f.bases);
            const route = doorName ? f.doorNames.get(doorName) : (routes.find((r) => routeRe(r).test(text)) || null);
            const head = /^['"`]([^'"`$]*)/.exec(text);   // a written head no AI route starts with: not AI
            const kind = door ? 'ai-door' : route ? 'ai-outside-door'
                : (head && !routes.some((r) => r.startsWith(head[1])) ? 'not-ai' : 'unresolved');
            out.push({ where: f.file + ':' + lineAt(f.text, m.index), call: door ? 'aiFetch' : m[0].replace(/[\s(,]+$/, ''),
                       form, route, kind, arg: raw.replace(/\s+/g, ' ').slice(0, 80) });
        }
    });
    return out;
}

/** Every .js file under js/, as [{ file: 'js/...', text }]. */
function jsTree(dir = path.join(ROOT, 'js'), out = []) {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, ent.name);
        if (ent.isDirectory()) jsTree(p, out);
        else if (ent.name.endsWith('.js')) {
            out.push({ file: path.relative(ROOT, p).split(path.sep).join('/'), text: fs.readFileSync(p, 'utf-8') });
        }
    }
    return out;
}

module.exports = { DOOR_FILE, aiCallCensus, requestCensus, jsTree };
