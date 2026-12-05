/*
 * Settings > Chats: the rows that do something (settingslift S7).
 *
 *   paintLocation  "Where your chats are saved" -- the folder, as seen from
 *                  the HyperRelay folder, the chat count, and Copy path
 *                  (GET /api/chats/location, server/routes/chat_location.py);
 *   exportChats    "Download all chats" -- one JSON file holding every chat
 *                  of this project, read through GET /api/chats and
 *                  GET /api/history (read-only);
 *   cleanUpChats   "Clean up old chat files" -- counts what deleted chats and
 *                  undone messages left behind (GET /api/cleanup/scan), asks
 *                  in the Settings dialog (C8, danger), then deletes through
 *                  POST /api/cleanup/execute, which re-derives the list itself.
 *
 * Every result is said on the row (data-action-result) and to a screen
 * reader through the row's live region; a toast is never the only place.
 * Styles: settings-row.css (S7 block).
 */
'use strict';

import { announce } from './settings-status.js';
import { confirm as askInDialog } from './settings-dialog.js';

var EXPORT_FORMAT = 'hyperrelay-chats';
var EXPORT_VERSION = 1;

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function plural(n, one, many) {
    return n + ' ' + (n === 1 ? one : many);
}

function reach(url, init) {
    if (typeof window.fetch !== 'function') {
        return Promise.reject(new Error('this page cannot reach HyperRelay'));
    }
    return window.fetch(url, init);
}

function getJson(url) {
    return reach(url).then(function (resp) {
        return resp.json().catch(function () { return null; }).then(function (body) {
            if (!resp.ok) {
                var why = (body && (body.error || body.message)) || ('the server answered ' + resp.status);
                throw new Error(why);
            }
            return body;
        });
    });
}

/* One line under the row's help saying what just happened. tone: ok | err | info */
function sayOnRow(row, text, tone) {
    var copy = row && row.querySelector ? row.querySelector('.hr-setting-copy') : null;
    if (!copy) return null;
    var line = copy.querySelector('[data-action-result]');
    if (!line) {
        line = el('div', 'hr-setting-result');
        line.setAttribute('data-action-result', '1');
        copy.appendChild(line);
    }
    while (line.firstChild) line.removeChild(line.firstChild);
    var glyph = el('i', tone === 'err' ? 'ri-error-warning-line'
        : (tone === 'ok' ? 'ri-check-line' : 'ri-information-line'));
    glyph.setAttribute('aria-hidden', 'true');
    line.appendChild(glyph);
    line.appendChild(el('span', null, text));
    line.setAttribute('data-tone', tone || 'info');
    line.hidden = false;
    announce(row, text);
    return line;
}

/* The button says what it is doing and cannot be pressed twice. */
function busy(btn, words) {
    var was = btn.textContent;
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    btn.textContent = words;
    return function done() {
        btn.disabled = false;
        btn.removeAttribute('aria-busy');
        btn.textContent = was;
    };
}

// ------------------------------------------------ Where your chats are saved

function copyText(text) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function' && window.isSecureContext) {
        return navigator.clipboard.writeText(text);
    }
    // A phone over plain http has no clipboard API: copy from a hidden field.
    return new Promise(function (resolve, reject) {
        var field = el('textarea');
        field.value = text;
        field.setAttribute('readonly', '');
        field.style.position = 'fixed';
        field.style.opacity = '0';
        document.body.appendChild(field);
        field.select();
        var ok = false;
        try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
        document.body.removeChild(field);
        if (ok) resolve(); else reject(new Error('this browser did not allow it'));
    });
}

function paintLocation(row, control, desc) {
    var copy = row.querySelector('.hr-setting-copy');
    var readout = el('div', 'hr-setting-readout');
    var folder = el('code', 'hr-setting-readout-path');
    folder.setAttribute('data-chats-folder', '1');
    var count = el('span', 'hr-setting-readout-count');
    count.setAttribute('data-chats-count', '1');
    readout.appendChild(folder);
    readout.appendChild(count);
    if (copy) copy.appendChild(readout);
    var btn = el('button', 'hr-set-btn hr-set-btn-secondary hr-setting-action',
        (desc.control && desc.control.button) || 'Copy path');
    btn.setAttribute('type', 'button');
    btn.setAttribute('data-copy-folder', '1');
    btn.setAttribute('aria-label', 'Copy the full path of the chats folder');
    btn.disabled = true;
    control.appendChild(btn);
    var fullPath = '';
    btn.addEventListener('click', function () {
        if (!fullPath) return;
        copyText(fullPath).then(function () {
            sayOnRow(row, 'Copied the full folder path. Paste it into File Explorer to open it.', 'ok');
        }, function (err) {
            sayOnRow(row, 'Could not copy the path: ' + ((err && err.message) || 'unknown reason') + '.', 'err');
        });
    });
    folder.textContent = 'Finding the folder...';
    return getJson('/api/chats/location').then(function (data) {
        folder.textContent = data.folder || '';
        folder.setAttribute('title', 'Inside the HyperRelay folder');
        count.textContent = plural(data.count || 0, 'chat', 'chats') + ' in this project';
        fullPath = data.path || '';
        btn.disabled = !fullPath;
    }).catch(function (err) {
        folder.textContent = '';
        sayOnRow(row, 'Could not find the chats folder: ' + err.message + '.', 'err');
    });
}

// ------------------------------------------------------ Download all chats

function today() {
    var d = new Date();
    var pad = function (n) { return (n < 10 ? '0' : '') + n; };
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
}

/* A chat file is a bare message list or a {chat_uuid, messages} envelope. */
function chatEntry(file, body) {
    if (Array.isArray(body)) return { file: file, messages: body };
    var entry = { file: file, messages: (body && Array.isArray(body.messages)) ? body.messages : [] };
    if (body && body.chat_uuid) entry.chat_uuid = body.chat_uuid;
    return entry;
}

function buildExport() {
    return getJson('/api/chats').then(function (data) {
        var files = (data && Array.isArray(data.files)) ? data.files : [];
        return Promise.all(files.map(function (file) {
            return getJson('/api/history?chat=' + encodeURIComponent(file)).then(function (body) {
                return chatEntry(file, body);
            });
        }));
    }).then(function (chats) {
        return {
            format: EXPORT_FORMAT,
            version: EXPORT_VERSION,
            exported_at: new Date().toISOString(),
            chats: chats
        };
    });
}

function saveFile(name, text) {
    var url = URL.createObjectURL(new Blob([text], { type: 'application/json' }));
    var link = el('a');
    link.href = url;
    link.download = name;
    link.style.display = 'none';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(function () { URL.revokeObjectURL(url); }, 60000);
}

function exportChats(btn, control, row) {
    var done = busy(btn, 'Downloading...');
    return buildExport().then(function (blob) {
        var name = 'hyperrelay-chats-' + today() + '.json';
        saveFile(name, JSON.stringify(blob, null, 2));
        done();
        sayOnRow(row, 'Downloaded ' + plural(blob.chats.length, 'chat', 'chats') + ' as ' + name + '.', 'ok');
    }).catch(function (err) {
        done();
        sayOnRow(row, 'Nothing was downloaded: ' + err.message + '.', 'err');
    });
}

// ------------------------------------------------- Clean up old chat files

function leftovers(scan) {
    var checkpoints = (scan && scan.checkpoints && scan.checkpoints.orphaned) || 0;
    var copies = (scan && scan.sidecars && scan.sidecars.count) || 0;
    return { checkpoints: checkpoints, copies: copies };
}

function whatGoes(found) {
    return plural(found.checkpoints, 'leftover checkpoint', 'leftover checkpoints') + ' and '
        + plural(found.copies, 'old undo copy', 'old undo copies');
}

function runCleanup() {
    return reach('/api/cleanup/execute', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ checkpoints: true, sidecars: true })
    }).then(function (resp) {
        return resp.json().catch(function () { return null; }).then(function (body) {
            if (!resp.ok || !body || body.ok === false) {
                throw new Error((body && (body.error || body.message)) || ('the server answered ' + resp.status));
            }
            return body;
        });
    });
}

function cleanUpChats(btn, control, row) {
    var done = busy(btn, 'Checking...');
    return getJson('/api/cleanup/scan').then(function (scan) {
        done();
        var found = leftovers(scan);
        if (!found.checkpoints && !found.copies) {
            sayOnRow(row, 'Nothing to clean up. Your chat files are tidy.', 'ok');
            return null;
        }
        var result = null;
        return askInDialog({
            danger: true,
            title: 'Clean up old chat files?',
            message: 'These are left over from chats you deleted and messages you undid.',
            consequence: whatGoes(found) + ' are deleted from this PC and cannot be brought back. '
                + 'Your current chats and files are not touched.',
            confirmLabel: 'Clean up',
            busyLabel: 'Cleaning up...',
            cancelLabel: 'Keep them',
            action: function () { return runCleanup().then(function (body) { result = body; }); }
        }).then(function (confirmed) {
            if (!confirmed || !result) return;
            sayOnRow(row, 'Cleaned up: ' + whatGoes({
                checkpoints: result.checkpoints_removed || 0,
                copies: result.sidecars_removed || 0
            }) + ' removed.', 'ok');
        });
    }).catch(function (err) {
        done();
        sayOnRow(row, 'Could not check for old files: ' + err.message + '.', 'err');
    });
}

const api = { paintLocation: paintLocation, exportChats: exportChats, cleanUpChats: cleanUpChats,
    buildExport: buildExport, sayOnRow: sayOnRow };

if (typeof window !== 'undefined') {
    window.SettingsChats = api;
}

export { paintLocation, exportChats, cleanUpChats, buildExport, sayOnRow };
