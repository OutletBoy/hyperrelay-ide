/*
 * refusal-card.js -- opus55bridge-d (D5). The card a person sees when the
 * model declines a request.
 *
 * Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md
 *
 * WHAT IT SAYS. What happened (the provider's safety check stopped it, and
 * the policy area when the provider names one), that nothing went wrong in
 * the chat (the half answer was not kept; the message is still there), and
 * what the person can do (reword it, or send it to another model). The words
 * come from the server (refusal.make_refusal) so every provider reads alike.
 *
 * WHAT "TRY ANOTHER MODEL" DOES. It opens a model list inside the card, built
 * from the same roster the model picker shows (window._cachedAgents, else
 * /api/agents) and written through the same setters (switchTarget,
 * setChatActiveModel). The desktop has no pop-up model picker to open (two
 * native selects), so the card carries the list itself on every layout.
 * Picking a model sends the SAME message with the SAME attachments to it --
 * one explicit action the person took. Nothing here ever retries on its own
 * or switches model without that pick.
 *
 * ONE CARD, TWO PATHS. Live: the stream handler calls RefusalCard.mount().
 * Saved chats: renderer.js calls RefusalCard.html() for a saved "refusal"
 * part. Clicks are delegated from document, so both paths behave the same.
 */
(function () {
    'use strict';

    var TITLE = 'This model declined the request';

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function html(part) {
        var p = part || {};
        var resend = p.resend || { message: '', attachments: [] };
        var explanation = String(p.explanation || '').trim();
        return (
            '<div class="refusal-card" data-refusal-card role="group" aria-label="' + esc(TITLE) + '"' +
            ' data-resend="' + esc(JSON.stringify(resend)) + '">' +
              '<div class="refusal-card-head">' +
                '<i class="fa-solid fa-circle-info refusal-card-glyph" aria-hidden="true"></i>' +
                '<span class="refusal-card-title">' + esc(TITLE) + '</span>' +
              '</div>' +
              '<p class="refusal-card-body">' + esc(p.message || '') + '</p>' +
              (explanation
                  ? '<p class="refusal-card-quote">The provider said: \u201c' + esc(explanation) + '\u201d</p>'
                  : '') +
              '<div class="refusal-card-actions">' +
                '<button type="button" class="refusal-card-try" data-refusal-try aria-expanded="false">' +
                  '<i class="fa-solid fa-arrows-rotate" aria-hidden="true"></i> Try another model' +
                '</button>' +
              '</div>' +
              '<div class="refusal-card-picker" data-refusal-picker hidden></div>' +
              '<p class="refusal-card-status" data-refusal-status aria-live="polite"></p>' +
            '</div>'
        );
    }

    function mount(container, part) {
        if (!container) { return null; }
        container.insertAdjacentHTML('beforeend', html(part));
        return container.lastElementChild;
    }

    /* ------------------------------------------------------------ roster */

    function currentAgentId() {
        var sel = document.getElementById('target-selector');
        return (sel && sel.value) || window.activeAgentId || '';
    }

    function loadAgents() {
        var cached = window._cachedAgents;
        var ready = (Array.isArray(cached) && cached.length)
            ? Promise.resolve(cached)
            : fetch('/api/agents').then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    var list = (data && (data.agents || data)) || [];
                    if (Array.isArray(list) && list.length) { window._cachedAgents = list; }
                    return Array.isArray(list) ? list : [];
                })
                .catch(function () { return []; });
        return ready.then(function (list) {
            return list.filter(function (a) { return a && !a.is_summarizer && a.enabled !== false; });
        });
    }

    function providerLabel(raw) {
        var names = {
            anthropic: 'Anthropic', openai: 'OpenAI', google: 'Google', vertex: 'Vertex',
            xai: 'xAI', deepseek: 'DeepSeek', claude_code: 'Claude Code'
        };
        var key = String(raw || '').toLowerCase();
        return names[key] || (raw || 'Other');
    }

    function fillPicker(card) {
        var picker = card.querySelector('[data-refusal-picker]');
        picker.textContent = '';
        var declined = currentAgentId();
        return loadAgents().then(function (list) {
            var others = list.filter(function (a) { return a.id !== declined; });
            if (!others.length) {
                var none = document.createElement('p');
                none.className = 'refusal-card-empty';
                none.textContent = 'No other model is set up yet. Add one in Settings, then try again.';
                picker.appendChild(none);
                return;
            }
            var hint = document.createElement('p');
            hint.className = 'refusal-card-hint';
            hint.textContent = 'Pick a model to send the same message to:';
            picker.appendChild(hint);
            var groups = {};
            var order = [];
            others.forEach(function (a) {
                var key = a.provider || 'other';
                if (!groups[key]) { groups[key] = []; order.push(key); }
                groups[key].push(a);
            });
            order.forEach(function (key) {
                var group = document.createElement('div');
                group.className = 'refusal-card-group';
                group.setAttribute('role', 'group');
                group.setAttribute('aria-label', providerLabel(key));
                var label = document.createElement('span');
                label.className = 'refusal-card-group-label';
                label.textContent = providerLabel(key);
                group.appendChild(label);
                groups[key].forEach(function (a) {
                    var btn = document.createElement('button');
                    btn.type = 'button';
                    btn.className = 'refusal-card-choice';
                    btn.setAttribute('data-refusal-pick', a.id);
                    btn.textContent = a.name || a.model || a.id;
                    if (a.model && a.name && a.model !== a.name) { btn.title = a.model; }
                    group.appendChild(btn);
                });
                picker.appendChild(group);
            });
        });
    }

    /* ------------------------------------------------------------ re-send */

    function toDataUrl(att) {
        // live card: the attachment is still in memory as a data URL
        if (att && typeof att.data === 'string' && att.data.indexOf('data:') === 0) {
            return Promise.resolve({ type: 'image', data: att.data, filename: att.filename || 'image',
                                     mime: att.mime || 'image/png' });
        }
        // saved paths are root-relative ("relay/attachments/..."); same rule
        // as history-poller.js uses to show them
        var url = String(att.path || '');
        if (url.charAt(0) !== '/') { url = '/' + url; }
        return fetch(url).then(function (r) {
            if (!r.ok) { throw new Error('could not load ' + (att.filename || 'an attachment')); }
            return r.blob();
        }).then(function (blob) {
            return new Promise(function (resolve, reject) {
                var reader = new FileReader();
                reader.onload = function () {
                    resolve({ type: 'image', data: reader.result, filename: att.filename || 'image',
                              mime: att.mime || blob.type || 'image/png' });
                };
                reader.onerror = function () { reject(new Error('could not read ' + (att.filename || 'an attachment'))); };
                reader.readAsDataURL(blob);
            });
        });
    }

    function writeModel(agent) {
        var sel = document.getElementById('target-selector');
        if (sel) { sel.value = agent.id; }
        window.activeAgentId = agent.id;
        if (typeof window.switchTarget === 'function') { window.switchTarget(agent.id); }
        if (typeof window.setChatActiveModel === 'function') {
            window.setChatActiveModel(window.currentChat || 'default.json', agent.id, '');
        }
        if (typeof window._reflectChatModelForActiveAgent === 'function') {
            window._reflectChatModelForActiveAgent();
        }
    }

    function setStatus(card, text, kind) {
        var status = card.querySelector('[data-refusal-status]');
        status.textContent = text;
        status.setAttribute('data-kind', kind || '');
    }

    function resend(card, agentId) {
        var data;
        try { data = JSON.parse(card.getAttribute('data-resend') || '{}'); } catch (e) { data = {}; }
        var text = String(data.message || '');
        var atts = Array.isArray(data.attachments) ? data.attachments : [];
        var agent = (window._cachedAgents || []).filter(function (a) { return a.id === agentId; })[0];
        if (!agent) { return; }
        if (!text && !atts.length) {
            setStatus(card, 'Could not find the message to send again. Reload the chat and try once more.', 'error');
            return;
        }
        var name = agent.name || agent.model || agent.id;
        Array.prototype.forEach.call(card.querySelectorAll('button'), function (b) { b.disabled = true; });
        card.querySelector('[data-refusal-picker]').hidden = true;
        card.querySelector('[data-refusal-try]').setAttribute('aria-expanded', 'false');
        setStatus(card, 'Sending the message to ' + name + '\u2026', 'busy');
        Promise.all(atts.map(toDataUrl)).then(function (attachments) {
            writeModel(agent);
            if (typeof window.sendMessageStreaming !== 'function') {
                throw new Error('the chat is not ready');
            }
            card.setAttribute('data-refusal-sent', agent.id);
            setStatus(card, 'Sent to ' + name + '. Its answer appears below.', 'done');
            return window.sendMessageStreaming(text, null, false, { attachments: attachments });
        }).catch(function (err) {
            console.warn('[RefusalCard] re-send failed:', err);
            Array.prototype.forEach.call(card.querySelectorAll('button'), function (b) { b.disabled = false; });
            if (typeof window.setComposerText === 'function' && text) { window.setComposerText(text); }
            setStatus(card, 'Could not send it (' + (err && err.message ? err.message : 'unknown error') +
                '). The words are back in the message box.', 'error');
        });
    }

    /* ------------------------------------------------------------ clicks */

    document.addEventListener('click', function (ev) {
        var target = ev.target && ev.target.closest ? ev.target : null;
        if (!target) { return; }
        var tryBtn = target.closest('[data-refusal-try]');
        if (tryBtn) {
            var card = tryBtn.closest('[data-refusal-card]');
            var picker = card.querySelector('[data-refusal-picker]');
            var opening = picker.hidden;
            picker.hidden = !opening;
            tryBtn.setAttribute('aria-expanded', opening ? 'true' : 'false');
            if (opening) {
                fillPicker(card).then(function () {
                    var first = picker.querySelector('button');
                    if (first) { first.focus(); }
                });
            }
            return;
        }
        var pick = target.closest('[data-refusal-pick]');
        if (pick) {
            resend(pick.closest('[data-refusal-card]'), pick.getAttribute('data-refusal-pick'));
        }
    });

    window.RefusalCard = { html: html, mount: mount };
})();
