// js/components/settings-tabs/agent-claude-code.js
// Claude Code auth helpers (status check + login), shared by the add + edit
// agent forms. Extracted from agent-crud.js (Option-B decomposition 2026-05-30).
// Consumed via window.* (onclick handlers in both forms) and -- for
// checkClaudeCodeStatus -- via ES import by agent-capabilities-ui.js
// (updateCapabilitiesUI triggers a status check on claude_code selection).

async function checkClaudeCodeStatus(context) {
    const badgeId = `cc-status-badge-${context}`;
    const msgId = `cc-auth-msg-${context}`;
    const loginBtnId = `cc-login-btn-${context}`;

    const badge = document.getElementById(badgeId);
    const msg = document.getElementById(msgId);
    const loginBtn = document.getElementById(loginBtnId);

    if (badge) { badge.textContent = 'Checking...'; badge.className = 'text-xs px-2 py-0.5 rounded-full bg-gray-700 text-gray-400'; }

    try {
        const res = await fetch('/api/claude-code/status');
        const data = await res.json();

        if (!data.installed) {
            if (badge) { badge.textContent = 'Not Installed'; badge.className = 'text-xs px-2 py-0.5 rounded-full bg-red-900/50 text-red-400'; }
            if (msg) { msg.textContent = 'Claude Code CLI not found. Download from claude.ai/code then run claude login.'; msg.classList.remove('hidden'); }
            if (loginBtn) loginBtn.classList.add('hidden');
        } else if (!data.authenticated) {
            if (badge) { badge.textContent = 'Not Logged In'; badge.className = 'text-xs px-2 py-0.5 rounded-full bg-yellow-900/50 text-yellow-400'; }
            if (msg) { msg.textContent = `CLI found (${data.version || 'unknown version'}). Not authenticated — click Login below.`; msg.classList.remove('hidden'); }
            if (loginBtn) loginBtn.classList.remove('hidden');
        } else {
            if (badge) { badge.textContent = 'Ready'; badge.className = 'text-xs px-2 py-0.5 rounded-full bg-green-900/50 text-green-400'; }
            if (msg) { msg.textContent = `Authenticated — ${data.version || 'Claude Code CLI'}`; msg.classList.remove('hidden'); }
            if (loginBtn) loginBtn.classList.add('hidden');
        }
    } catch (err) {
        if (badge) { badge.textContent = 'Error'; badge.className = 'text-xs px-2 py-0.5 rounded-full bg-red-900/50 text-red-400'; }
        console.error('[Claude Code Status]', err);
    }
}

async function initiateClaudeCodeLogin(context) {
    const loginBtnId = `cc-login-btn-${context}`;
    const msgId = `cc-auth-msg-${context}`;
    const loginBtn = document.getElementById(loginBtnId);
    const msg = document.getElementById(msgId);

    if (loginBtn) { loginBtn.disabled = true; loginBtn.textContent = 'Starting login...'; }

    try {
        const res = await fetch('/api/claude-code/login', { method: 'POST' });
        const data = await res.json();

        if (data.error) {
            if (data.pc_only && msg) {
                // Another device (the phone): the sign-in would open a browser on
                // the PC, so the server refused it -- say why in the form itself.
                msg.textContent = data.error;
                msg.classList.remove('hidden');
            }
            if (typeof showToast === 'function') showToast(`Login error: ${data.error}`, 'error');
            if (loginBtn) { loginBtn.disabled = false; loginBtn.innerHTML = '<i class="fa-solid fa-key mr-1"></i>Login with Claude Code'; }
            return;
        }

        // Show the output (should contain the OAuth URL)
        if (msg && data.output) {
            msg.innerHTML = `<pre class="text-[10px] text-green-300 whitespace-pre-wrap break-all">${data.output}</pre><p class="text-[10px] text-gray-400 mt-1">${data.message || ''}</p>`;
            msg.classList.remove('hidden');
        }
        if (loginBtn) { loginBtn.disabled = false; loginBtn.innerHTML = '<i class="fa-solid fa-key mr-1"></i>Login with Claude Code'; }
    } catch (err) {
        if (typeof showToast === 'function') showToast('Network error starting login', 'error');
        if (loginBtn) { loginBtn.disabled = false; loginBtn.innerHTML = '<i class="fa-solid fa-key mr-1"></i>Login with Claude Code'; }
    }
}

window.checkClaudeCodeStatus = checkClaudeCodeStatus;
window.initiateClaudeCodeLogin = initiateClaudeCodeLogin;

// Only checkClaudeCodeStatus has an ES consumer (agent-capabilities-ui.js).
// initiateClaudeCodeLogin is window-only (onclick) -> no ES export (spec 3.4
// "no more, no less"; matches the Task-0 binding table).
export { checkClaudeCodeStatus };
