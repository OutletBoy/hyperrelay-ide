// js/components/explorer-delete.js
// explorerpro-1 (D6, delete half): delete asks first, the way VS Code does
// with explorer.confirmDelete on.
//
//   Delete        -> "Delete 'x'?  You can restore it from the Recycle Bin."
//                    [Cancel] [Move to Recycle Bin]
//   ...but when the server says the Recycle Bin cannot take it (a drive whose
//   bin is off, a network drive, too big), the question changes and says why:
//                 -> "'x' can't go to the Recycle Bin" + the reason
//                    "Delete it permanently instead?"  [Cancel] [Delete Permanently]
//   Shift+Delete  -> "Permanently delete 'x'?"  (with the file count for a
//                    folder) [Cancel] [Delete Permanently]
//
// Nothing is ever deleted permanently without one of the two permanent
// questions being answered yes. The modal is the app's ModalShell; the
// destructive eyebrow is layered on for the permanent questions only.
//
// explorerpro-2: a question about something that CANNOT be undone opens with
// the focus on Cancel, so a stray Enter never deletes; Esc cancels. The
// Recycle Bin question (undoable) opens on its own button, as VS Code's does.
// Several chosen items get ONE question that names how many and lists them.

'use strict';

function _plural(n, word) {
    return n + ' ' + word + (n === 1 ? '' : 's');
}

function _para(text, className) {
    const p = document.createElement('p');
    p.className = className || 'exp-delete-line';
    p.textContent = text;
    return p;
}

function _contents(info) {
    if (!info.is_folder) return '';
    const parts = [_plural(info.files, 'file')];
    if (info.folders) parts.push(_plural(info.folders, 'folder'));
    return parts.join(' and ');
}

function _button(label, className, testid) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = className;
    b.textContent = label;
    b.setAttribute('data-testid', testid);
    return b;
}

const LIST_MAX = 10;   // names listed in a many-item question; the rest are counted

function _nameList(names) {
    const list = document.createElement('ul');
    list.className = 'exp-delete-list';
    list.setAttribute('data-testid', 'explorer-delete-list');
    names.slice(0, LIST_MAX).forEach((name) => {
        const li = document.createElement('li');
        li.textContent = name;
        list.appendChild(li);
    });
    if (names.length > LIST_MAX) {
        const li = document.createElement('li');
        li.className = 'exp-delete-more';
        li.textContent = 'and ' + (names.length - LIST_MAX) + ' more';
        list.appendChild(li);
    }
    return list;
}

function _ask({ title, eyebrow, lines, names, confirmLabel, destructive }) {
    return new Promise((resolve) => {
        const body = document.createElement('div');
        body.className = 'exp-delete-body';
        body.setAttribute('data-testid', 'explorer-delete-detail');
        lines.filter(Boolean).forEach(line => body.appendChild(_para(line)));
        if (names && names.length) body.appendChild(_nameList(names));
        const footer = document.createElement('div');
        footer.className = 'exp-delete-actions';
        const cancel = _button('Cancel', 'btn btn-sm', 'explorer-delete-cancel');
        const confirm = _button(confirmLabel, destructive ? 'btn btn-sm btn-destructive' : 'btn btn-sm exp-btn-primary',
            'explorer-delete-confirm');
        footer.appendChild(cancel);
        footer.appendChild(confirm);

        let settled = false;
        function done(answer) {
            if (settled) return;
            settled = true;
            document.removeEventListener('keydown', onKey, true);
            window.modalShell.close();
            resolve(answer);
        }
        function onKey(e) {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); done(false); }
        }
        window.modalShell.open({
            title,
            eyebrow: eyebrow || '',
            body,
            footer,
            shortcut: destructive
                ? 'Esc or Enter cancel'
                : 'Esc cancel · Enter ' + confirmLabel,
            closeOnEsc: false,
            closeOnScrim: false,
        });
        cancel.addEventListener('click', () => done(false));
        confirm.addEventListener('click', () => done(true));
        document.addEventListener('keydown', onKey, true);
        // Cannot be undone: Enter must land on Cancel.
        (destructive ? cancel : confirm).focus();
    });
}

async function _json(response) {
    try { return await response.json(); } catch (e) { return {}; }
}

// A request that never reaches the server (connection lost, server stopped)
// is an ordinary failure with words for the person, never a thrown error
// that leaves a delete half-done and unsaid.
const NO_SERVER = 'could not reach the server';
async function _call(url, init) {
    try {
        const response = await (window.hrProjectFetch || fetch)(url, init);
        return { ok: response.ok, status: response.status, data: await _json(response) };
    } catch (e) {
        return { ok: false, status: 0, data: { error: NO_SERVER } };
    }
}

// showToast writes its message as markup; a file name is text.
export function toastText(message, kind) {
    const safe = String(message).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    if (typeof window.showToast === 'function') window.showToast(safe, kind);
}
const _toast = toastText;

async function _deleteRequest(path, permanent) {
    return _call('/api/files/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path, permanent }),
    });
}

function _askPermanent(info, reason) {
    const name = info.name;
    const what = _contents(info);
    if (reason) {
        return _ask({
            title: "'" + name + "' can't go to the Recycle Bin",
            eyebrow: 'destructive · cannot be undone',
            lines: [reason,
                'Delete it permanently instead? This cannot be undone.',
                what ? 'The folder and everything in it (' + what + ') will be deleted.' : ''],
            confirmLabel: 'Delete Permanently',
            destructive: true,
        });
    }
    return _ask({
        title: "Permanently delete '" + name + "'?",
        eyebrow: 'destructive · cannot be undone',
        lines: ['It will be deleted permanently and will not go to the Recycle Bin. This cannot be undone.',
            what ? 'The folder and everything in it (' + what + ') will be deleted.' : ''],
        confirmLabel: 'Delete Permanently',
        destructive: true,
    });
}

/**
 * Ask, then delete. Resolves to true when the item was deleted.
 * @param {string} path  project-relative, forward slashes
 * @param {object} opts
 * @param {boolean} [opts.permanent]  Shift+Delete
 * @param {function(string)} [opts.announce]  screen-reader status line
 */
export async function confirmAndDelete(path, opts) {
    opts = opts || {};
    const announce = opts.announce || function () {};
    const infoReply = await _call('/api/files/delete-info?path=' + encodeURIComponent(path));
    const info = infoReply.data;
    if (!infoReply.ok) {
        _toast('Cannot delete: ' + (info.error || ('HTTP ' + infoReply.status)), 'error');
        return false;
    }
    let permanent = !!opts.permanent;
    let yes;
    if (permanent) {
        yes = await _askPermanent(info, '');
    } else if (info.can_recycle) {
        const what = _contents(info);
        yes = await _ask({
            title: "Delete '" + info.name + "'?",
            lines: ['You can restore it from the Recycle Bin.',
                what ? 'The folder holds ' + what + '.' : ''],
            confirmLabel: 'Move to Recycle Bin',
            destructive: false,
        });
    } else {
        permanent = true;
        yes = await _askPermanent(info, info.reason);
    }
    if (!yes) return false;

    let reply = await _deleteRequest(path, permanent);
    if (reply.status === 409 && reply.data.code === 'not_recycled') {
        // The bin could take it a moment ago and cannot now: ask again, with the reason.
        if (!(await _askPermanent(info, reply.data.reason || reply.data.error))) return false;
        reply = await _deleteRequest(path, true);
    }
    if (reply.status !== 200) {
        _toast("Could not delete '" + info.name + "': " + (reply.data.error || ('HTTP ' + reply.status)), 'error');
        announce("Could not delete " + info.name);
        return false;
    }
    if (reply.data.recycled) {
        _toast("Moved '" + info.name + "' to the Recycle Bin.", 'success');
        announce('Moved ' + info.name + ' to the Recycle Bin');
    } else if (reply.data.warning) {
        _toast("Windows deleted '" + info.name + "' permanently -- it did not go to the Recycle Bin.", 'warning');
        announce('Deleted ' + info.name + ' permanently');
    } else {
        _toast("Deleted '" + info.name + "' permanently.", 'success');
        announce('Deleted ' + info.name + ' permanently');
    }
    return true;
}

// ------------------------------------------------------------ several items

function _noun(infos) {
    const folders = infos.filter(i => i.is_folder).length;
    if (folders === 0) return _plural(infos.length, 'file');
    if (folders === infos.length) return _plural(infos.length, 'folder');
    return _plural(infos.length, 'item');
}

function _inside(infos) {
    const files = infos.filter(i => i.is_folder).reduce((n, i) => n + (i.files || 0), 0);
    const folders = infos.filter(i => i.is_folder).reduce((n, i) => n + (i.folders || 0), 0);
    if (!files && !folders) return '';
    const parts = [_plural(files, 'file')];
    if (folders) parts.push(_plural(folders, 'folder'));
    return 'The folders and everything in them (' + parts.join(' and ') + ') will be deleted.';
}

/**
 * Ask ONCE, then delete every item in `paths` (project-relative; the caller
 * has already dropped items inside a chosen folder). Resolves to the number
 * deleted.
 */
export async function confirmAndDeleteMany(paths, opts) {
    opts = opts || {};
    const announce = opts.announce || function () {};
    const infos = [];
    for (const path of paths) {
        const reply = await _call('/api/files/delete-info?path=' + encodeURIComponent(path));
        const info = reply.data;
        if (!reply.ok) {
            _toast("Cannot delete '" + path.split('/').pop() + "': " + (info.error || ('HTTP ' + reply.status)) +
                '. Nothing was deleted.', 'error');
            return 0;
        }
        infos.push(Object.assign({ path }, info));
    }
    const noun = _noun(infos);
    const names = infos.map(i => i.name);
    const blocked = infos.filter(i => !i.can_recycle);
    let permanent = !!opts.permanent || blocked.length > 0;
    let yes;
    if (opts.permanent) {
        yes = await _ask({
            title: 'Permanently delete ' + noun + '?',
            eyebrow: 'destructive · cannot be undone',
            lines: ['They will be deleted permanently and will not go to the Recycle Bin. This cannot be undone.',
                _inside(infos)],
            names, confirmLabel: 'Delete Permanently', destructive: true,
        });
    } else if (permanent) {
        yes = await _ask({
            title: 'These ' + noun + " can't all go to the Recycle Bin",
            eyebrow: 'destructive · cannot be undone',
            lines: blocked.slice(0, 3).map(b => "'" + b.name + "': " + b.reason)
                .concat(['Delete all ' + noun + ' permanently instead? This cannot be undone.', _inside(infos)]),
            names, confirmLabel: 'Delete Permanently', destructive: true,
        });
    } else {
        yes = await _ask({
            title: 'Delete ' + noun + '?',
            lines: ['You can restore them from the Recycle Bin.', _inside(infos).replace('will be deleted', 'go too')],
            names, confirmLabel: 'Move to Recycle Bin', destructive: false,
        });
    }
    if (!yes) return 0;

    let recycled = 0;
    let gone = 0;          // deleted permanently
    let surprised = false; // asked to recycle, Windows deleted for good
    const failed = [];
    const refused = [];
    for (const info of infos) {
        const reply = await _deleteRequest(info.path, permanent);
        if (reply.status === 409 && reply.data.code === 'not_recycled') { refused.push(info); continue; }
        if (reply.status !== 200) { failed.push(info.name + ' (' + (reply.data.error || 'HTTP ' + reply.status) + ')'); continue; }
        if (reply.data.recycled) recycled++;
        else { gone++; if (reply.data.warning) surprised = true; }
    }
    if (refused.length) {
        // The bin could take them a moment ago and cannot now: ask again, with the reason.
        const again = await _ask({
            title: _noun(refused) + " can't go to the Recycle Bin",
            eyebrow: 'destructive · cannot be undone',
            lines: ['Delete them permanently instead? This cannot be undone.'],
            names: refused.map(i => i.name), confirmLabel: 'Delete Permanently', destructive: true,
        });
        for (const info of again ? refused : []) {
            const reply = await _deleteRequest(info.path, true);
            if (reply.status === 200) gone++;
            else failed.push(info.name + ' (' + (reply.data.error || 'HTTP ' + reply.status) + ')');
        }
    }
    // ONE toast for the whole delete (toasts share one corner).
    const said = [];
    if (recycled) said.push('Moved ' + _plural(recycled, 'item') + ' to the Recycle Bin.');
    if (gone) {
        said.push(surprised ? 'Windows deleted ' + _plural(gone, 'item') + ' permanently -- they did not go to the Recycle Bin.'
            : 'Deleted ' + _plural(gone, 'item') + ' permanently.');
    }
    if (failed.length) {
        said.push('Could not delete ' + failed.length + ' of ' + infos.length + ': ' + failed.slice(0, 3).join(', ') +
            (failed.length > 3 ? ' and ' + (failed.length - 3) + ' more' : '') + '.');
    }
    if (said.length) {
        _toast(said.join(' '), failed.length ? 'error' : (surprised ? 'warning' : 'success'));
        announce(said.join(' '));
    }
    return recycled + gone;
}
