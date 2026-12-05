// js/components/settings-tabs/presets-tab.js
// Presets: apply the universal pinpals.md preset / copy BUNDLED-SKILLS into the
// user's ACTIVE project. Live files from the HyperRelay root, always.
//
// settingslift S6 (GROK-2's defect: the panel painted into #settings-tab-content,
// not the Settings host it was given). renderPresetsTab(container, part) draws
// into `container`: part 'pinpals' is the Workflow preset row's control (the
// preset list and Apply), part 'skills' the Bundled skills row's (Copy skills).
// Called with no container it paints both into the old tab's content area.
// Both overwrite files, so both ask first through the Settings dialog (S3).

(function () {

let _presets = [];
let _loading = null;

function _el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function _load() {
    if (_loading) return _loading;
    _loading = fetch('/api/presets/list')
        .then(res => (res.ok ? res.json() : { presets: [] }))
        .catch(() => ({ presets: [] }))
        .then(data => { _presets = (data && data.presets) || []; _loading = null; return _presets; });
    return _loading;
}

// The preset the Workflow preset row has picked; the skills copy uses the same.
function _chosenPreset() {
    const select = document.querySelector('[data-preset-select]');
    return (select && select.value) || (_presets[0] && _presets[0].name) || 'default';
}

// Where a row says what happened: under its label (C4), else under the control.
function _resultLine(host) {
    const row = typeof host.closest === 'function' ? host.closest('.hr-setting-row') : null;
    const copy = row && row.querySelector('.hr-setting-copy');
    const line = _el('p', 'hr-set-panel-result');
    line.setAttribute('data-preset-result', '1');
    line.setAttribute('role', 'status');
    line.hidden = true;
    (copy || host).appendChild(line);
    return line;
}

function _paintPinpals(host) {
    const actions = _el('div', 'hr-set-panel-actions');
    const select = _el('select', 'hr-setting-select');
    select.setAttribute('data-preset-select', '1');
    select.setAttribute('aria-label', 'Preset to apply');
    if (_presets.length) {
        _presets.forEach(p => {
            const opt = _el('option', null, p.nickname ? p.nickname + ' (' + p.file + ')' : p.file);
            opt.value = p.name;
            select.appendChild(opt);
        });
    } else {
        const none = _el('option', null, 'No presets found');
        none.value = '';
        select.appendChild(none);
        select.disabled = true;
    }
    const apply = _el('button', 'hr-set-btn hr-set-btn-secondary', 'Apply');
    apply.setAttribute('type', 'button');
    apply.setAttribute('data-preset-apply', '1');
    apply.setAttribute('aria-label', 'Apply the workflow preset');
    apply.disabled = !_presets.length;
    const said = _resultLine(host);
    apply.addEventListener('click', () => applyPreset('pinpals', said));
    actions.appendChild(select);
    actions.appendChild(apply);
    host.appendChild(actions);
}

function _paintSkills(host) {
    const copy = _el('button', 'hr-set-btn hr-set-btn-secondary', 'Copy skills');
    copy.setAttribute('type', 'button');
    copy.setAttribute('data-preset-copy', '1');
    copy.setAttribute('aria-label', 'Copy the bundled skills into this project');
    copy.disabled = !_presets.length;
    const said = _resultLine(host);
    copy.addEventListener('click', () => applyPreset('skills', said));
    host.appendChild(copy);
}

async function renderPresetsTab(container, part) {
    const host = (container && container.nodeType === 1)
        ? container : document.getElementById('settings-tab-content');
    if (!host) return;
    await _load();
    if (part === 'pinpals') { _paintPinpals(host); return; }
    if (part === 'skills') { _paintSkills(host); return; }
    // The old tab: both, one under the other.
    host.textContent = '';
    const wrap = _el('div', 'hr-set-presets-legacy');
    [['Workflow preset', _paintPinpals], ['Bundled skills', _paintSkills]].forEach(([title, paint]) => {
        const section = _el('div', 'hr-set-presets-legacy-part');
        section.appendChild(_el('h3', 'hr-set-presets-legacy-title', title));
        paint(section);
        wrap.appendChild(section);
    });
    host.appendChild(wrap);
}

function _tell(line, text, tone) {
    if (!line) return;
    line.textContent = text;
    line.setAttribute('data-tone', tone);
    line.hidden = false;
}

async function applyPreset(target, resultLine) {
    const preset = _chosenPreset();
    const ok = await window.SettingsDialog.confirm({
        danger: true,
        eyebrow: 'Replaces files in your project',
        title: target === 'pinpals' ? 'Apply the preset rules file?' : 'Copy the bundled skills?',
        consequence: target === 'pinpals'
            ? 'Any pinpals.md already in your open project\'s root is overwritten.'
            : 'Your project\'s BUNDLED-SKILLS folder is replaced, not merged. Skills you added to it are lost.',
        confirmLabel: target === 'pinpals' ? 'Overwrite pinpals.md' : 'Replace the folder',
        cancelLabel: 'Keep files'
    });
    if (!ok) return;
    const notify = typeof window.showNotification === 'function' ? window.showNotification : () => {};
    try {
        const res = await fetch('/api/presets/apply', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ preset, target }),
        });
        const data = await res.json();
        if (!res.ok) {
            const why = data.error || 'Preset apply failed';
            _tell(resultLine, 'Nothing was changed: ' + why + '.', 'err');
            notify(why, 'error');
            return;
        }
        const done = target === 'pinpals'
            ? 'Applied. ' + data.copied + ' is now in your project.'
            : (typeof data.skills === 'number'
                ? 'Copied ' + data.skills + (data.skills === 1 ? ' skill' : ' skills') + ' into your project.'
                : 'Copied ' + data.files + ' files into your project.');
        _tell(resultLine, done, 'ok');
        notify(done, 'success');
    } catch (e) {
        _tell(resultLine, 'Nothing was changed: ' + e.message + '.', 'err');
        notify('Preset apply failed: ' + e.message, 'error');
    }
}

window.renderPresetsTab = renderPresetsTab;
window.applyPreset = applyPreset;

})();
