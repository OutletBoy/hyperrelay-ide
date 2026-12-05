// ================================================================
// T6.8a — User Rules Preset Management
// Extracted from index.html lines 1051–1387
// ================================================================

let userRulesPresets = [];

function _normUserRulesPresetName(name) {
    return (name || '').trim().toLowerCase();
}

function _setUserRulesPresetStatus(message, kind = 'info') {
    const el = document.getElementById('user-rules-preset-status');
    if (!el) return;
    el.textContent = message || '';
    el.classList.remove('text-gray-400', 'text-red-400', 'text-green-400', 'text-amber-300');
    if (kind === 'error') el.classList.add('text-red-400');
    else if (kind === 'success') el.classList.add('text-green-400');
    else if (kind === 'warn') el.classList.add('text-amber-300');
    else el.classList.add('text-gray-400');
}

function _setDisabled(el, disabled) {
    if (!el) return;
    const d = !!disabled;
    el.disabled = d;
    el.classList.toggle('opacity-50', d);
    el.classList.toggle('cursor-not-allowed', d);
}

function _getSelectedUserRulesPresetId() {
    const select = document.getElementById('user-rules-preset-select');
    return (select && select.value) ? select.value : '';
}

function _getSelectedUserRulesPreset() {
    const presetId = _getSelectedUserRulesPresetId();
    return presetId ? userRulesPresets.find(p => p.id === presetId) : null;
}

function validateNewUserRulesPresetName() {
    const nameInput = document.getElementById('user-rules-preset-new-name');
    const createBtn = document.getElementById('user-rules-preset-create-btn');
    if (!nameInput || !createBtn) return;

    const name = nameInput.value.trim();
    if (!name) {
        _setDisabled(createBtn, true);
        return;
    }

    const exists = userRulesPresets.some(p => _normUserRulesPresetName(p.name) === _normUserRulesPresetName(name));
    _setDisabled(createBtn, exists);
    if (exists) {
        _setUserRulesPresetStatus('Preset name already exists. Choose a different name.', 'warn');
    }
}

function validateSelectedUserRulesPresetName() {
    const preset = _getSelectedUserRulesPreset();
    const nameInput = document.getElementById('user-rules-preset-selected-name');
    const updateBtn = document.getElementById('user-rules-preset-update-btn');
    if (!nameInput || !updateBtn) return;

    if (!preset) {
        _setDisabled(updateBtn, true);
        return;
    }

    const newName = nameInput.value.trim();
    if (!newName) {
        _setDisabled(updateBtn, true);
        _setUserRulesPresetStatus('Preset name cannot be empty.', 'warn');
        return;
    }

    const conflicts = userRulesPresets.some(p => _normUserRulesPresetName(p.name) === _normUserRulesPresetName(newName) && p.id !== preset.id);
    _setDisabled(updateBtn, conflicts);
    if (conflicts) {
        _setUserRulesPresetStatus('Another preset already uses that name.', 'warn');
    }
}

function onUserRulesPresetSelected() {
    const preset = _getSelectedUserRulesPreset();
    const presetSelect = document.getElementById('user-rules-preset-select');
    const nameInput = document.getElementById('user-rules-preset-selected-name');
    const loadBtn = document.getElementById('user-rules-preset-load-btn');
    const updateBtn = document.getElementById('user-rules-preset-update-btn');
    const deleteBtn = document.getElementById('user-rules-preset-delete-btn');

    if (nameInput) {
        nameInput.value = preset ? (preset.name || '') : '';
        nameInput.disabled = !preset;
        nameInput.classList.toggle('opacity-50', !preset);
        nameInput.classList.toggle('cursor-not-allowed', !preset);
    }

    _setDisabled(loadBtn, !preset);
    _setDisabled(deleteBtn, !preset);

    if (preset) {
        _setUserRulesPresetStatus(`Selected preset: ${preset.name}`, 'info');
        validateSelectedUserRulesPresetName();
    } else {
        const textarea = document.getElementById('user-rules-text');
        const currentText = textarea ? textarea.value.trim() : '';
        if (nameInput && presetSelect && presetSelect.value === '__custom__' && currentText) {
            nameInput.value = 'Custom (current rules)';
        }
        _setUserRulesPresetStatus(currentText ? 'Current rules are custom (not saved as a preset).' : '', 'info');
        _setDisabled(updateBtn, true);
    }

    validateNewUserRulesPresetName();
}

async function refreshUserRulesPresets() {
    try {
        const res = await fetch('/api/user_rules_presets');
        if (res.ok) {
            const data = await res.json();
            userRulesPresets = data.presets || [];
            const select = document.getElementById('user-rules-preset-select');
            if (select) {
                const prev = select.value;
                const textarea = document.getElementById('user-rules-text');
                const currentText = textarea ? textarea.value : '';
                const norm = (t) => {
                    const s = (t || '').replace(/\r\n/g, '\n');
                    let lines = s.split('\n').map(line => line.replace(/[ \t]+$/g, ''));
                    while (lines.length && lines[0].trim() === '') lines.shift();
                    while (lines.length && lines[lines.length - 1].trim() === '') lines.pop();
                    return lines.join('\n');
                };
                const nCurrent = norm(currentText);

                select.innerHTML = '<option value="">-- Select a preset --</option>';
                userRulesPresets.forEach(p => {
                    select.innerHTML += `<option value="${p.id}">${p.name}</option>`;
                });
                if (prev && userRulesPresets.some(p => p.id === prev)) {
                    select.value = prev;
                } else {
                    const matched = nCurrent ? userRulesPresets.find(p => norm(p.text) === nCurrent) : null;
                    if (matched) {
                        select.value = matched.id;
                    } else if (nCurrent) {
                        const customOption = document.createElement('option');
                        customOption.value = '__custom__';
                        customOption.textContent = 'Custom (current rules)';
                        select.insertBefore(customOption, select.children[1] || null);
                        select.value = '__custom__';
                    } else {
                        select.value = '';
                    }
                }
            }
            console.log('[Phase 4] Loaded', userRulesPresets.length, 'user rules presets');
            onUserRulesPresetSelected();
        }

    } catch (e) {
        console.error('[Phase 4] Failed to load presets:', e);
    }
}

function loadUserRulesPreset() {
    const select = document.getElementById('user-rules-preset-select');
    const textarea = document.getElementById('user-rules-text');
    if (!select || !textarea) return;

    const preset = _getSelectedUserRulesPreset();
    if (!preset) {
        showToast('Select a preset first', 'info');
        return;
    }

    textarea.value = preset.text || '';
    showToast(`Loaded preset: ${preset.name}`, 'success');
    _setUserRulesPresetStatus(`Loaded "${preset.name}" into editor.`, 'success');
}

async function saveUserRulesPreset() {
    const nameInput = document.getElementById('user-rules-preset-new-name');
    const textarea = document.getElementById('user-rules-text');
    if (!nameInput || !textarea) return;

    const name = nameInput.value.trim();
    if (!name) {
        showToast('Enter a preset name', 'info');
        return;
    }

    if (userRulesPresets.some(p => _normUserRulesPresetName(p.name) === _normUserRulesPresetName(name))) {
        showToast('Preset name already exists', 'error');
        _setUserRulesPresetStatus('Preset name already exists. Choose a different name.', 'warn');
        return;
    }

    const text = textarea.value;

    try {
        const res = await fetch('/api/user_rules_presets', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, text })
        });

        if (res.ok) {
            const data = await res.json();
            showToast(`Created preset: ${name}`, 'success');
            _setUserRulesPresetStatus(`Created "${name}".`, 'success');
            nameInput.value = '';
            await refreshUserRulesPresets();
            const select = document.getElementById('user-rules-preset-select');
            if (select && data && data.id) {
                select.value = data.id;
            }
            onUserRulesPresetSelected();
        } else {
            const data = await res.json();
            const msg = (data && data.error) ? data.error : 'Unknown';
            showToast('Failed to save: ' + msg, 'error');
            _setUserRulesPresetStatus(msg, 'error');
        }
    } catch (e) {
        showToast('Error saving preset: ' + e.message, 'error');
        _setUserRulesPresetStatus(e.message, 'error');
    }
}

async function deleteUserRulesPreset() {
    const select = document.getElementById('user-rules-preset-select');
    if (!select) return;

    const presetId = select.value;
    if (!presetId || presetId === '__custom__') {
        showToast('Select a preset to delete', 'info');
        return;
    }

    const preset = userRulesPresets.find(p => p.id === presetId);
    if (!preset) return;

    if (!confirm(`Delete preset "${preset.name}"? This cannot be undone.`)) return;

    try {
        const res = await fetch(`/api/user_rules_presets/${presetId}`, {
            method: 'DELETE'
        });

        if (res.ok) {
            showToast(`Deleted preset: ${preset.name}`, 'success');
            _setUserRulesPresetStatus(`Deleted "${preset.name}".`, 'success');
            await refreshUserRulesPresets();
            select.value = '';
            onUserRulesPresetSelected();
        } else {
            const data = await res.json();
            const msg = (data && data.error) ? data.error : 'Unknown';
            showToast('Failed to delete: ' + msg, 'error');
            _setUserRulesPresetStatus(msg, 'error');
        }
    } catch (e) {
        showToast('Error deleting preset: ' + e.message, 'error');
        _setUserRulesPresetStatus(e.message, 'error');
    }
}

/**
 * Phase 4: Update an existing preset with current editor content
 * Sends {id, name, text} to POST /api/user_rules_presets
 */
async function updateUserRulesPreset() {
    const select = document.getElementById('user-rules-preset-select');
    const nameInput = document.getElementById('user-rules-preset-selected-name');
    const textarea = document.getElementById('user-rules-text');
    if (!select || !nameInput || !textarea) return;

    const presetId = select.value;
    if (!presetId || presetId === '__custom__') {
        showToast('Select a preset to update', 'info');
        return;
    }

    const preset = userRulesPresets.find(p => p.id === presetId);
    if (!preset) {
        showToast('Preset not found', 'error');
        return;
    }

    const newName = nameInput.value.trim();
    if (!newName) {
        showToast('Preset name cannot be empty', 'error');
        _setUserRulesPresetStatus('Preset name cannot be empty.', 'error');
        return;
    }

    // Check for name conflict (if renaming)
    if (_normUserRulesPresetName(newName) !== _normUserRulesPresetName(preset.name)) {
        const conflict = userRulesPresets.some(p =>
            _normUserRulesPresetName(p.name) === _normUserRulesPresetName(newName) && p.id !== presetId
        );
        if (conflict) {
            showToast('Another preset already has that name', 'error');
            _setUserRulesPresetStatus('Another preset already uses that name.', 'error');
            return;
        }
    }

    const text = textarea.value;

    try {
        const res = await fetch('/api/user_rules_presets', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: presetId, name: newName, text })
        });

        if (res.ok) {
            showToast(`Updated preset: ${newName}`, 'success');
            _setUserRulesPresetStatus(`Saved changes to "${newName}".`, 'success');
            await refreshUserRulesPresets();
            // Re-select the updated preset
            if (select) select.value = presetId;
            onUserRulesPresetSelected();
        } else {
            const data = await res.json();
            const msg = (data && data.error) ? data.error : 'Unknown error';
            showToast('Failed to update: ' + msg, 'error');
            _setUserRulesPresetStatus(msg, 'error');
        }
    } catch (e) {
        showToast('Error updating preset: ' + e.message, 'error');
        _setUserRulesPresetStatus(e.message, 'error');
    }
}

// ── Window Exposures ──
window.validateNewUserRulesPresetName = validateNewUserRulesPresetName;
window.validateSelectedUserRulesPresetName = validateSelectedUserRulesPresetName;
window.onUserRulesPresetSelected = onUserRulesPresetSelected;
window.refreshUserRulesPresets = refreshUserRulesPresets;
window.loadUserRulesPreset = loadUserRulesPreset;
window.saveUserRulesPreset = saveUserRulesPreset;
window.deleteUserRulesPreset = deleteUserRulesPreset;
window.updateUserRulesPreset = updateUserRulesPreset;

// ── Exports ──
export {
    validateNewUserRulesPresetName,
    validateSelectedUserRulesPresetName,
    onUserRulesPresetSelected,
    refreshUserRulesPresets,
    loadUserRulesPreset,
    saveUserRulesPreset,
    deleteUserRulesPreset,
    updateUserRulesPreset
};
