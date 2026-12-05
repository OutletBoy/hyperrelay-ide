/**
 * question-card.js -- Inline question card for AskUserQuestion flow.
 *
 * Renders 1-4 structured questions with radio/checkbox options and an
 * automatic "Other" free-text fallback.  Submitting posts the answers
 * to /api/engine-rebuild/answer-question, which resumes the paused
 * agent turn.
 */

const _ANSWER_ENDPOINT = '/api/engine-rebuild/answer-question';

function _esc(value) {
    return String(value || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

/**
 * Build the HTML for a single question panel.
 * @param {object} q          - { question, header, options, multiSelect }
 * @param {number} idx        - zero-based question index
 * @param {string} cardId     - parent card DOM id
 */
function _renderQuestion(q, idx, cardId) {
    const inputType = q.multiSelect ? 'checkbox' : 'radio';
    const groupName = `${cardId}-q${idx}`;

    let optionsHtml = '';
    const options = Array.isArray(q.options) ? q.options : [];

    for (let i = 0; i < options.length; i++) {
        const opt = options[i];
        optionsHtml += `
            <label class="qc-option" data-idx="${i}">
                <input type="${inputType}" name="${groupName}" value="${_esc(opt.label)}">
                <div class="qc-option-body">
                    <span class="qc-option-label">${_esc(opt.label)}</span>
                    <span class="qc-option-desc">${_esc(opt.description)}</span>
                </div>
            </label>`;
    }

    // "Other" free-text option (always appended)
    optionsHtml += `
        <label class="qc-option qc-option-other" data-idx="other">
            <input type="${inputType}" name="${groupName}" value="__other__">
            <div class="qc-option-body">
                <span class="qc-option-label">Other</span>
                <input type="text"
                       class="qc-other-input"
                       id="${cardId}-q${idx}-other-text"
                       placeholder="Type your answer..."
                       onclick="event.stopPropagation()">
            </div>
        </label>`;

    return `
        <div class="qc-question" data-question-idx="${idx}">
            <div class="qc-question-header">
                <span class="qc-chip">${_esc(q.header)}</span>
                <span class="qc-question-text">${_esc(q.question)}</span>
            </div>
            <div class="qc-options">
                ${optionsHtml}
            </div>
        </div>`;
}

/**
 * Render a full question card into the chat stream.
 *
 * @param {object}      eventData  - SSE payload: { session_id, questions }
 * @param {HTMLElement}  container  - DOM element to append the card into
 */
export function renderQuestionCard(eventData, container) {
    const sessionId = eventData.session_id || '';
    const questions = Array.isArray(eventData.questions) ? eventData.questions : [];
    if (!questions.length) return;

    const cardId = 'qcard-' + Date.now();

    // Question navigation for multi-question cards
    let navHtml = '';
    if (questions.length > 1) {
        let dots = '';
        for (let i = 0; i < questions.length; i++) {
            dots += `<button class="qc-nav-dot ${i === 0 ? 'active' : ''}"
                         data-page="${i}"
                         onclick="window._qcNavigate('${cardId}', ${i})">${i + 1}</button>`;
        }
        navHtml = `<div class="qc-nav">${dots}</div>`;
    }

    let questionsHtml = '';
    for (let i = 0; i < questions.length; i++) {
        questionsHtml += _renderQuestion(questions[i], i, cardId);
    }

    const cardHtml = `
        <div id="${cardId}" class="qc-card" data-session-id="${_esc(sessionId)}">
            <div class="qc-title-bar">
                <i class="fa-solid fa-circle-question qc-title-icon"></i>
                <span class="qc-title-text">Question from AI</span>
            </div>
            ${navHtml}
            <div class="qc-questions-wrapper">
                ${questionsHtml}
            </div>
            <div class="qc-footer">
                <button class="qc-btn qc-btn-skip"
                        onclick="window._qcSkip('${cardId}', '${_esc(sessionId)}')">Skip</button>
                <button class="qc-btn qc-btn-submit"
                        onclick="window._qcSubmit('${cardId}', '${_esc(sessionId)}')">Submit</button>
            </div>
        </div>`;

    container.insertAdjacentHTML('beforeend', cardHtml);

    // Show only the first question page
    if (questions.length > 1) {
        const panels = container.querySelector(`#${cardId}`).querySelectorAll('.qc-question');
        panels.forEach((p, i) => {
            p.style.display = i === 0 ? '' : 'none';
        });
    }

    // Auto-select "Other" radio when typing in the text input
    const card = document.getElementById(cardId);
    if (card) {
        card.querySelectorAll('.qc-other-input').forEach(input => {
            input.addEventListener('focus', () => {
                const radio = input.closest('.qc-option-other').querySelector('input[type="radio"], input[type="checkbox"]');
                if (radio) radio.checked = true;
            });
        });
    }

    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}


// -- Global handlers (attached to window for onclick access) ---------------

window._qcNavigate = function(cardId, page) {
    const card = document.getElementById(cardId);
    if (!card) return;
    card.querySelectorAll('.qc-question').forEach((p, i) => {
        p.style.display = i === page ? '' : 'none';
    });
    card.querySelectorAll('.qc-nav-dot').forEach((dot, i) => {
        dot.classList.toggle('active', i === page);
    });
};

window._qcSkip = async function(cardId, sessionId) {
    const card = document.getElementById(cardId);
    if (!card) return;

    _setCardState(card, 'loading', 'Skipping...');

    try {
        const res = await fetch(_ANSWER_ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: sessionId, answers: {} }),
        });
        if (res.ok) {
            _setCardState(card, 'skipped', 'Skipped');
        } else {
            _setCardState(card, 'error', 'Skip failed');
        }
    } catch (err) {
        console.error('[QuestionCard] skip error:', err);
        _setCardState(card, 'error', 'Skip failed');
    }
};

window._qcSubmit = async function(cardId, sessionId) {
    const card = document.getElementById(cardId);
    if (!card) return;

    // Collect answers from all questions
    const answers = {};
    card.querySelectorAll('.qc-question').forEach(qEl => {
        const idx = qEl.dataset.questionIdx;
        const questionText = qEl.querySelector('.qc-question-text')?.textContent || '';
        const groupName = `${cardId}-q${idx}`;
        const checked = qEl.querySelectorAll(`input[name="${groupName}"]:checked`);

        if (checked.length === 0) return;

        const values = [];
        checked.forEach(input => {
            if (input.value === '__other__') {
                const otherInput = qEl.querySelector('.qc-other-input');
                const otherText = otherInput ? otherInput.value.trim() : '';
                if (otherText) values.push(otherText);
            } else {
                values.push(input.value);
            }
        });

        if (values.length > 0) {
            answers[questionText] = values.length === 1 ? values[0] : values.join(', ');
        }
    });

    if (Object.keys(answers).length === 0) {
        // Flash a hint: select at least one option
        const footer = card.querySelector('.qc-footer');
        if (footer && !footer.querySelector('.qc-hint')) {
            const hint = document.createElement('span');
            hint.className = 'qc-hint';
            hint.textContent = 'Select at least one option';
            footer.prepend(hint);
            setTimeout(() => hint.remove(), 3000);
        }
        return;
    }

    _setCardState(card, 'loading', 'Submitting...');

    try {
        const res = await fetch(_ANSWER_ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: sessionId, answers }),
        });
        if (res.ok) {
            _setCardState(card, 'submitted', 'Submitted');
        } else {
            _setCardState(card, 'error', 'Submit failed -- try again');
        }
    } catch (err) {
        console.error('[QuestionCard] submit error:', err);
        _setCardState(card, 'error', 'Submit failed -- try again');
    }
};


function _collectAnswerSummary(card) {
    const lines = [];
    card.querySelectorAll('.qc-question').forEach(qEl => {
        const question = qEl.querySelector('.qc-question-text')?.textContent || '';
        const checked = qEl.querySelectorAll('input[type="radio"]:checked, input[type="checkbox"]:checked');
        const values = [];
        checked.forEach(input => {
            if (input.value === '__other__') {
                const otherInput = qEl.querySelector('.qc-other-input');
                if (otherInput && otherInput.value.trim()) values.push(otherInput.value.trim());
            } else {
                values.push(input.value);
            }
        });
        if (values.length) {
            lines.push(`<span class="qc-summary-q">${_esc(question)}</span> <span class="qc-summary-a">${_esc(values.join(', '))}</span>`);
        }
    });
    return lines;
}

function _collapseCard(card) {
    const nav = card.querySelector('.qc-nav');
    if (nav) nav.style.display = 'none';
    const wrapper = card.querySelector('.qc-questions-wrapper');
    if (wrapper) wrapper.style.display = 'none';
}

function _setCardState(card, state, label) {
    const footer = card.querySelector('.qc-footer');
    if (!footer) return;

    if (state === 'loading') {
        footer.innerHTML = `
            <div class="qc-status qc-status-loading">
                <i class="fa-solid fa-circle-notch fa-spin"></i> ${_esc(label)}
            </div>`;
        return;
    }

    if (state === 'submitted' || state === 'skipped') {
        card.remove();
        return;
    }

    if (state === 'error') {
        footer.innerHTML = `
            <div class="qc-status qc-status-error">
                <i class="fa-solid fa-exclamation-triangle"></i> ${_esc(label)}
            </div>`;
    }
}
