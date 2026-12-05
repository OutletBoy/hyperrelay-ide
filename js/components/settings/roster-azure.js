/*
 * Azure OpenAI in the Add model form (sf-1b, plan decision 13).
 *
 * Fields: endpoint, API key (typed, or a saved Azure key), API version, and a
 * deployment dropdown filled by the server's deployments call. When the list
 * cannot be read the deployment is typed, labelled "typed, not verified".
 * The saved agent is provider "openai" with the Azure base URL the server
 * returned, so chat runs through the existing OpenAI path -- no new bridge.
 * A typed key is sent once with the save, then removed from the page and
 * shown only as a mask.
 */
'use strict';

var DEPLOYMENTS_URL = '/api/engine-rebuild/agent-capabilities/azure-deployments';
var TYPED_LABEL = 'typed, not verified';
var ENTER_KEY = '__enter__';
var AZURE_ID = 'azure_openai';

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    if (!node) return;
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

function option(value, label) {
    var o = el('option');
    o.value = value;
    o.setAttribute('value', value);
    o.textContent = label;
    return o;
}

function field(label, control, help) {
    var wrap = el('div', 'hr-roster-field');
    var l = el('label', 'hr-roster-field-label', label);
    wrap.appendChild(l);
    wrap.appendChild(control);
    if (help) wrap.appendChild(el('p', 'hr-roster-field-help', help));
    return wrap;
}

function input(attr, label, placeholder, type) {
    var i = el('input', 'hr-roster-input');
    i.setAttribute(attr, '1');
    i.setAttribute('aria-label', label);
    if (placeholder) i.setAttribute('placeholder', placeholder);
    if (type) i.setAttribute('type', type);
    i.setAttribute('autocomplete', 'off');
    return i;
}

function q(root, sel) { return root.querySelector(sel); }

function savedAzureKeys(keys) {
    return (keys || []).filter(function (k) { return k && k.provider === AZURE_ID; });
}

function paintAzureFields(form, keys) {
    var block = el('div', 'hr-roster-azure');
    block.setAttribute('data-azure-fields', '1');
    block.hidden = true;
    block.setAttribute('hidden', 'true');

    block.appendChild(field('Endpoint',
        input('data-azure-endpoint', 'Azure endpoint',
            'https://your-resource.openai.azure.com', 'url'),
        'Your Azure OpenAI resource address, from the Azure portal.'));

    var keySel = el('select', 'hr-roster-select');
    keySel.setAttribute('data-azure-key-select', '1');
    keySel.setAttribute('aria-label', 'Azure API key');
    savedAzureKeys(keys).forEach(function (k) {
        var from = (k.agent_ids || [])[0] || '';
        keySel.appendChild(option(from, k.name || k.preview || 'Saved Azure key'));
    });
    keySel.appendChild(option(ENTER_KEY, 'Enter a key'));
    var keyVal = input('data-azure-key-value', 'Azure key value', 'API key', 'password');
    var keyWrap = field('API key', keySel, 'Keys are never shown again after you save.');
    keyWrap.appendChild(keyVal);
    block.appendChild(keyWrap);
    function syncKey() {
        var typed = keySel.value === ENTER_KEY;
        keyVal.hidden = !typed;
        if (typed) keyVal.removeAttribute('hidden');
        else keyVal.setAttribute('hidden', 'true');
    }
    keySel.addEventListener('change', syncKey);
    syncKey();

    block.appendChild(field('API version',
        input('data-azure-api-version', 'API version', 'v1 (default)'),
        'Leave empty to use v1. Use preview only for preview features.'));

    var load = el('button', 'hr-roster-btn', 'Find deployments');
    load.setAttribute('type', 'button');
    load.setAttribute('data-azure-load', '1');
    block.appendChild(load);

    var dep = el('select', 'hr-roster-select');
    dep.setAttribute('data-azure-deployment', '1');
    dep.setAttribute('aria-label', 'Deployment');
    dep.appendChild(option('', 'Find deployments first'));
    var depWrap = field('Deployment', dep, 'The deployment name you chose in Azure.');
    depWrap.setAttribute('data-azure-deployment-field', '1');
    block.appendChild(depWrap);

    var status = el('p', 'hr-roster-field-help');
    status.setAttribute('data-azure-status', '1');
    status.setAttribute('aria-live', 'polite');
    block.appendChild(status);

    load.addEventListener('click', function () { loadDeployments(block); });
    form.appendChild(block);
    return block;
}

function keyPayload(block) {
    var sel = q(block, '[data-azure-key-select]');
    var val = q(block, '[data-azure-key-value]');
    if (sel && sel.value && sel.value !== ENTER_KEY) return { key_from_agent: sel.value };
    return { api_key: (val && val.value) || '' };
}

function paintTypedDeployment(block, dep) {
    empty(dep);
    dep.appendChild(option('', 'Type the deployment name'));
    var host = q(block, '[data-azure-deployment-field]');
    if (q(block, '[data-azure-deployment-typed]')) return;
    var typed = input('data-azure-deployment-typed', 'Deployment name', 'deployment name');
    var label = el('span', 'hr-roster-typed', TYPED_LABEL);
    label.setAttribute('data-typed-not-verified', '1');
    host.appendChild(typed);
    host.appendChild(label);
}

function clearTypedDeployment(block) {
    ['[data-azure-deployment-typed]', '[data-azure-deployment-field] [data-typed-not-verified]']
        .forEach(function (sel) {
            var n = q(block, sel);
            if (n && n.parentNode) n.parentNode.removeChild(n);
        });
}

async function loadDeployments(block) {
    var dep = q(block, '[data-azure-deployment]');
    var status = q(block, '[data-azure-status]');
    var body = Object.assign({
        endpoint: (q(block, '[data-azure-endpoint]') || {}).value || '',
        api_version: (q(block, '[data-azure-api-version]') || {}).value || ''
    }, keyPayload(block));
    status.textContent = 'Looking up deployments...';
    var data = null;
    var resp;
    try {
        resp = await fetch(DEPLOYMENTS_URL, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        data = await resp.json();
    } catch (err) {
        data = null;
    }
    if (resp && resp.status === 400) {
        status.textContent = (data && data.error) || 'Check the endpoint and key.';
        status.setAttribute('data-azure-error', '1');
        return block;
    }
    status.removeAttribute('data-azure-error');
    block.setAttribute('data-azure-base-url', (data && data.chat_base_url) || '');
    var rows = (data && data.ok && data.deployments) || [];
    if (!rows.length) {
        paintTypedDeployment(block, dep);
        status.textContent = 'Could not read the deployment list with this key. '
            + 'Type the deployment name instead.';
        return block;
    }
    clearTypedDeployment(block);
    empty(dep);
    dep.appendChild(option('', 'Choose a deployment'));
    rows.forEach(function (r) {
        var o = option(r.deployment, r.model ? r.deployment + ' (' + r.model + ')' : r.deployment);
        if (r.model) o.setAttribute('data-deployment-model', r.model);
        dep.appendChild(o);
    });
    status.textContent = 'Found ' + rows.length + ' deployment' + (rows.length === 1 ? '' : 's') + '.';
    return block;
}

function selectedModel(dep) {
    var opts = dep ? dep.querySelectorAll('option') : [];
    var i;
    for (i = 0; i < opts.length; i++) {
        if (opts[i].value === dep.value) return opts[i].getAttribute('data-deployment-model') || '';
    }
    return '';
}

/* The agent record for the save, or {error} in plain words. */
function readAzureAgent(block) {
    var base = block.getAttribute('data-azure-base-url') || '';
    var dep = q(block, '[data-azure-deployment]');
    var typed = q(block, '[data-azure-deployment-typed]');
    var deployment = (typed && typed.value) || (dep && dep.value) || '';
    if (!base) return { error: 'Find deployments first, so the endpoint is checked.' };
    if (!deployment) return { error: 'Choose or type a deployment.' };
    var key = keyPayload(block);
    if (!key.key_from_agent && !key.api_key) return { error: 'Enter the API key.' };
    var agent = {
        provider: 'openai',
        base_url: base,
        model: deployment,
        name: 'Azure ' + deployment,
        azure: {
            endpoint: (q(block, '[data-azure-endpoint]') || {}).value || '',
            api_version: (q(block, '[data-azure-api-version]') || {}).value || '',
            deployment_model: typed && typed.value ? '' : selectedModel(dep),
            verified: !(typed && typed.value)
        }
    };
    if (key.key_from_agent) agent.api_key_from_agent = key.key_from_agent;
    else agent.api_key = key.api_key;
    return { agent: agent };
}

/* After a save: the typed key leaves the page; a mask stands in its place. */
function scrubKey(block) {
    var val = q(block, '[data-azure-key-value]');
    if (!val) return;
    var secret = String(val.value || '');
    val.value = '';
    var mask = el('span', 'hr-roster-masked', secret.length >= 8 ? '••••' + secret.slice(-4) : '••••');
    mask.setAttribute('data-key-saved-mask', '1');
    if (val.parentNode) {
        val.parentNode.removeChild(val);
    }
    var sel = q(block, '[data-azure-key-select]');
    if (sel && sel.parentNode) sel.parentNode.appendChild(mask);
}

function isAzureAgent(agent) {
    return !!(agent && agent.parameters && agent.parameters.azure_openai);
}

export {
    AZURE_ID,
    paintAzureFields,
    loadDeployments,
    readAzureAgent,
    scrubKey,
    isAzureAgent
};
