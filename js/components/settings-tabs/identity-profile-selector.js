const DEFAULT_IDENTITY_PROFILE_ID = 'shared-default';
const DEFAULT_IDENTITY_PROFILE_NAME = 'Shared Default';
const DEFAULT_IDENTITY_PROFILE_DESCRIPTION = 'Default profile shared across newly created agents.';

function _getSelectId(context) {
    return context === 'edit' ? 'edit-identity-profile-id' : 'agent-identity-profile-id';
}

function _buildOptionLabel(profile) {
    const suffix = profile.description ? ` — ${profile.description}` : '';
    return `${profile.name}${suffix}`;
}

function _refreshMountedSelectors() {
    ['add', 'edit'].forEach((context) => {
        const select = document.getElementById(_getSelectId(context));
        if (!select) {
            return;
        }
        refreshIdentityProfileSelect(context, select.value || DEFAULT_IDENTITY_PROFILE_ID);
    });
}

let _identityProfiles = [];

function _normalizeIdentityProfiles(profiles) {
    const options = Array.isArray(profiles) ? profiles.filter(Boolean).map(profile => ({
        id: String(profile.id || '').trim(),
        name: String(profile.name || profile.id || DEFAULT_IDENTITY_PROFILE_NAME).trim(),
        description: String(profile.description || '').trim(),
        scope: String(profile.scope || 'global').trim(),
        source: String(profile.source || 'native').trim(),
    })).filter(profile => profile.id) : [];

    if (!options.some(profile => profile.id === DEFAULT_IDENTITY_PROFILE_ID)) {
        options.unshift({
            id: DEFAULT_IDENTITY_PROFILE_ID,
            name: DEFAULT_IDENTITY_PROFILE_NAME,
            description: DEFAULT_IDENTITY_PROFILE_DESCRIPTION,
            scope: 'global',
            source: 'native',
        });
    }

    return options;
}

function setIdentityProfileOptions(profiles) {
    _identityProfiles = _normalizeIdentityProfiles(profiles);
    _refreshMountedSelectors();
    window.dispatchEvent(new CustomEvent('identity-profile-options-updated', {
        detail: { profiles: _identityProfiles },
    }));
    return _identityProfiles;
}

function getIdentityProfileOptions() {
    if (_identityProfiles.length === 0) {
        return setIdentityProfileOptions([]);
    }
    return _identityProfiles;
}

function getIdentityProfileLabel(profileId) {
    const targetProfileId = String(profileId || DEFAULT_IDENTITY_PROFILE_ID).trim() || DEFAULT_IDENTITY_PROFILE_ID;
    const match = getIdentityProfileOptions().find(profile => profile.id === targetProfileId);
    return match ? match.name : targetProfileId;
}

function renderIdentityProfileSelect(context, selectedProfileId = DEFAULT_IDENTITY_PROFILE_ID) {
    const selectId = _getSelectId(context);
    const title = context === 'edit' ? 'Identity Profile' : 'Identity Profile';
    const description = 'Binds this model to a reusable identity bundle without changing its provider or model. Manage bundles in Customizations → Identity → Profile Library.';
    return `
        <div class="space-y-2">
            <label class="text-sm font-semibold text-gray-300 block">${title}</label>
            <select id="${selectId}" class="w-full bg-[#1e1e1e] border border-[#3f3f46] rounded px-4 py-3 text-gray-300 focus:outline-none focus:border-purple-500"></select>
            <p class="text-xs text-gray-500"><i class="fa-solid fa-id-badge mr-1"></i>${description}</p>
        </div>
    `;
}

function refreshIdentityProfileSelect(context, selectedProfileId = DEFAULT_IDENTITY_PROFILE_ID) {
    const selectId = _getSelectId(context);
    const select = document.getElementById(selectId);
    if (!select) return;

    const profiles = getIdentityProfileOptions();
    const normalizedSelectedProfileId = String(selectedProfileId || DEFAULT_IDENTITY_PROFILE_ID).trim() || DEFAULT_IDENTITY_PROFILE_ID;
    while (select.firstChild) {
        select.removeChild(select.firstChild);
    }
    profiles.forEach(profile => {
        const option = document.createElement('option');
        option.value = profile.id;
        option.textContent = _buildOptionLabel(profile);
        option.selected = profile.id === normalizedSelectedProfileId;
        select.appendChild(option);
    });

    if (!profiles.some(profile => profile.id === normalizedSelectedProfileId)) {
        select.value = DEFAULT_IDENTITY_PROFILE_ID;
    }
}

function getSelectedIdentityProfileId(context) {
    const selectId = _getSelectId(context);
    const select = document.getElementById(selectId);
    return String(select?.value || DEFAULT_IDENTITY_PROFILE_ID).trim() || DEFAULT_IDENTITY_PROFILE_ID;
}

window.setIdentityProfileOptions = setIdentityProfileOptions;
window.getIdentityProfileOptions = getIdentityProfileOptions;
window.getIdentityProfileLabel = getIdentityProfileLabel;
window.renderIdentityProfileSelect = renderIdentityProfileSelect;
window.refreshIdentityProfileSelect = refreshIdentityProfileSelect;
window.getSelectedIdentityProfileId = getSelectedIdentityProfileId;

export {
    getIdentityProfileLabel,
    getIdentityProfileOptions,
    getSelectedIdentityProfileId,
    refreshIdentityProfileSelect,
    renderIdentityProfileSelect,
    setIdentityProfileOptions,
};
