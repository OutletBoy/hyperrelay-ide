/**
 * rebuild-approval-card.js -- In-stream tool-approval card for the Rebuild
 * engine's A2 approval channel (C2 Slice E1 / A2b).
 *
 * Renders the `approval_request` SSE event as a 3-action card:
 *   Yes   (accept) -> POST action:'accept' -- run the tool as shown
 *   No    (deny)   -> POST action:'deny'   -- skip; the agent reacts and continues
 *   Other (steer)  -> reveal a text input; POST action:'steer' + steer_text
 *
 * Posts to /api/engine-rebuild/approve, which resolves the paused agent turn.
 * The card shows the REAL, payload-pinned tool input (what executes verbatim on
 * accept). Field-name note: this event keys the tool name `tool_name` (NOT
 * `name` as on tool_use). Mirrors js/components/question-card.js; the file-mod
 * diff/preview view is adapted from the legacy handler (HyperRelay's own IP).
 * The scoped stylesheet is registered via index.html (the codebase convention
 * for every component CSS, mirroring the sibling question-card.css).
 */

const _APPROVE_ENDPOINT = '/api/engine-rebuild/approve';
const _FILE_MOD_TOOLS = ['write_file', 'patch_file', 'create_file'];

// Monotonic per-session counter for card DOM ids (N6). Date.now() could collide
// when two approval cards render inside the same millisecond; a counter cannot.
// N5 (C2 Slice E2b -- gates now live): the three action buttons + the steer keydown
// are wired via addEventListener AFTER insertion, with cardId and sessionId
// closure-captured -- NOT interpolated into inline onclick/onkeydown attributes.
// That removes the JS-string-inside-an-HTML-attribute escaping hazard entirely: no
// value ever reaches an executable inline-handler context. _esc still guards the
// HTML-text/attribute contexts (the payload render + the data-* id attributes).
let _racSeq = 0;

function _esc(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Confinement T0 (spec 6.3): display-only effect class from the tool name.
// NOT a security decision -- the verdict is already made server-side.
const EFFECT_CLASSES = {
    file_write: 'WRITE', file_edit: 'WRITE', patch_file: 'WRITE',
    write_file: 'WRITE', create_file: 'WRITE',
    file_delete: 'DELETE',
    bash: 'EXECUTE', powershell: 'EXECUTE', repl: 'EXECUTE',
};

function _effectClass(toolName) {
    return EFFECT_CLASSES[toolName] || 'ACTION';
}

function _renderEffectsStrip(eventData) {
    // All content set via textContent -- decision reason + path are server
    // strings that may embed model-authored path text; never innerHTML (lens 3).
    const strip = document.createElement('div');
    strip.className = 'rac-effects';

    const cls = document.createElement('span');
    cls.className = 'rac-effect-class rac-effect-' + _effectClass(eventData.tool_name).toLowerCase();
    cls.textContent = _effectClass(eventData.tool_name);
    strip.appendChild(cls);

    if (eventData.decision_resolved_path) {
        const path = document.createElement('span');
        path.className = 'rac-effect-path';
        path.textContent = eventData.decision_resolved_path;
        strip.appendChild(path);
    }

    if (eventData.decision_never_auto) {
        const badge = document.createElement('span');
        badge.className = 'rac-effect-neverauto';
        badge.textContent = 'ALWAYS ASKS';
        badge.title = 'This action class is never auto-approved, in any mode.';
        strip.appendChild(badge);
    }

    if (eventData.decision_reason) {
        const why = document.createElement('div');
        why.className = 'rac-effect-reason';
        why.textContent = eventData.decision_reason;
        strip.appendChild(why);
    }
    return strip;
}

// A3-R5 (ADR-063 dec-1/3): the reviewer's PRIVATE recommendation on a band card. Each
// verdict carries a color accent that is ALWAYS paired with an icon + text label (never
// color alone -- frontend-design-master §7): allow=green / card=amber / refuse=rose.
// R4-c (LA-directed 2026-07-23): every label LEADS with the concrete button the
// recommendation maps to ("Yes"/"No" -- the user's first question), then the
// nuance. "Other" is never a reviewer outcome: the verdict space maps
// allow->Yes and card/refuse->No; Other (steer) is user-initiated only.
//
// EM-DASH SWEEP 2026-07-26: all three labels were "Yes — allow" / "No — review it
// yourself" / "No — advise against", and the middle one is the IDENTICAL SHAPE to the
// third button's retired "No — do this instead" -- the label the product owner read
// aloud as the run-on "No do this instead". Same defect, same card, one row apart; the
// copy pass of 2026-07-25 fixed the button and left these standing. The R4-c
// lead-with-the-button rule is UNCHANGED (the pill is what a user scans for the
// verdict, so the explicit Yes/No polarity stays and the icon does not have to carry
// it) -- only the sentence boundary moved from a thin mark into a period.
const _REC_META = {
    allow:            { label: 'Yes. Allow it.',           cls: 'rac-rec-allow',  icon: 'fa-circle-check' },
    card:             { label: 'No. Review it yourself.',  cls: 'rac-rec-card',   icon: 'fa-circle-question' },
    refuse_recommend: { label: 'No. Advise against it.',   cls: 'rac-rec-refuse', icon: 'fa-circle-exclamation' },
};

// Client-side mapping for the Reviewer's Choice shortcut (NO new backend action): an
// 'allow' recommendation applies Accept; a 'card'/'refuse' recommendation applies Deny
// (the card's EXISTING deny path). Returns null for an unknown verdict (button not shown).
function _recMappedAction(verdict) {
    if (verdict === 'allow') return 'accept';
    if (verdict === 'card' || verdict === 'refuse_recommend') return 'deny';
    return null;
}

// Build the recommendation strip as textContent-only DOM (the reviewer's reason is
// MODEL-GENERATED -- never innerHTML; lens 3). Returns null when there is no
// recommendation, so a plain card renders exactly as it did before R5.
function _renderRecommendation(eventData) {
    const verdict = eventData.a3_recommendation ?? '';
    const meta = _REC_META[verdict];
    if (!meta) return null;

    const strip = document.createElement('div');
    strip.className = 'rac-recommendation';

    // Header: label + a clear "private to you" cue (the acting model cannot see this).
    const head = document.createElement('div');
    head.className = 'rac-rec-head';
    const headIcon = document.createElement('i');
    headIcon.className = 'fa-solid fa-user-shield rac-rec-head-icon';
    head.appendChild(headIcon);
    const title = document.createElement('span');
    title.className = 'rac-rec-title';
    title.textContent = 'Reviewer’s recommendation';
    head.appendChild(title);
    const priv = document.createElement('span');
    priv.className = 'rac-rec-private';
    priv.textContent = 'visible only to you';
    priv.title = 'The acting model cannot see this recommendation -- it is shown to you alone.';
    head.appendChild(priv);
    strip.appendChild(head);

    // Verdict pill (icon + text + color) + reviewer attribution.
    const line = document.createElement('div');
    line.className = 'rac-rec-line';
    const pill = document.createElement('span');
    pill.className = 'rac-rec-verdict ' + meta.cls;
    const pillIcon = document.createElement('i');
    pillIcon.className = 'fa-solid ' + meta.icon;
    pill.appendChild(pillIcon);
    pill.appendChild(document.createTextNode(' ' + meta.label));
    line.appendChild(pill);
    const who = eventData.a3_recommendation_reviewer ?? '';
    if (who) {
        const by = document.createElement('span');
        by.className = 'rac-rec-by';
        by.textContent = 'by ' + who;   // reviewer display name -- textContent
        line.appendChild(by);
    }
    strip.appendChild(line);

    // The reviewer's reason (model-generated -> textContent). Visible BEFORE any click,
    // so the user reads the rationale before applying the Reviewer's Choice shortcut.
    const reason = eventData.a3_recommendation_reason ?? '';
    if (reason) {
        const why = document.createElement('div');
        why.className = 'rac-rec-reason';
        why.textContent = reason;
        strip.appendChild(why);
    }
    return strip;
}

// A3-R6 (ADR-064 dec 4): the subtle "Reviewer unavailable" card hint. Renders ONLY when a
// recommendation was EXPECTED but the consult failed after failover (a3_reviewer_unavailable).
// A deliberately-OFF reviewer sends this False -> a clean card with NO hint (the user chose
// no guard; per-card nagging is noise). textContent-only, icon+text paired (never color
// alone), never blocks the card's actions. Returns null when there is nothing to hint.
function _renderUnavailableHint(eventData) {
    if (!eventData.a3_reviewer_unavailable) return null;
    const hint = document.createElement('div');
    hint.className = 'rac-reviewer-unavailable';
    const icon = document.createElement('i');
    icon.className = 'fa-solid fa-plug-circle-exclamation rac-unavail-icon';
    icon.setAttribute('aria-hidden', 'true');
    hint.appendChild(icon);
    const txt = document.createElement('span');
    txt.className = 'rac-unavail-text';
    // Static literal (no untrusted data) -- honest, non-blocking: names the missed review.
    txt.textContent = 'Reviewer unavailable -- this action is shown for your decision without a review.';
    hint.appendChild(txt);
    return hint;
}

// aimakeup C3: makeup_write's question -- the WHOLE new text beside the old (a soul is read in
// every chat where it is on). Panes scroll on their own and stack below 720 px (CSS); no
// context -> the JSON view. The guard's and size limit's refusals never reach a card.
const _MAKEUP_WORDS = {
    soul: ['Its soul now', 'Its soul after this change',
        'The AI wants to rewrite its soul. The soul is part of every chat where it is switched on.'],
    dreams: ['Its dreams now', 'Its dreams after this change',
        'The AI wants to rewrite its dreams. The dreams are part of every chat where they are switched on.'],
    personality: ['The personality now', 'The personality after this change',
        'The AI wants to change a personality in the library.'],
    diary: ['The entry now', 'The entry after this change',
        'The AI wants to change an entry in its diary.'],
};

function _makeupContext(toolName, context) {
    const ok = (toolName === 'makeup_write' || toolName === 'diary_write') && context && typeof context === 'object';
    return ok && _MAKEUP_WORDS[context.kind] && typeof context.after === 'string' ? context : null;
}

function _makeupPane(cls, heading, text, emptyNote) {
    const body = text ? _esc(text) : `<span class="rac-makeup-empty">${_esc(emptyNote)}</span>`;
    return `<div class="rac-makeup-pane ${cls}"><div class="rac-makeup-head">${_esc(heading)}</div>`
        + `<pre class="rac-makeup-text" tabindex="0" role="region" aria-label="${_esc(heading)}">${body}</pre></div>`;
}

function _renderMakeup(ctx) {
    const [nowHead, afterHead, lead] = _MAKEUP_WORDS[ctx.kind];
    const isAdd = typeof ctx.before !== 'string';
    const isDiaryDelete = ctx.kind === 'diary' && ctx.action === 'delete';
    const leadText = isAdd ? `The AI wants to add the personality ${ctx.name || ''} to the library.`
        : isDiaryDelete ? `The AI wants to remove the entry ${ctx.name || ''} from its diary.` : lead;
    const panes = isAdd
        ? _makeupPane('rac-makeup-after', 'The new personality', ctx.after, '(empty)')
        : _makeupPane('rac-makeup-before', nowHead, ctx.before, '(empty)')
          + _makeupPane('rac-makeup-after', afterHead, ctx.after,
              ctx.kind === 'diary' ? 'This entry is removed' : '(empty: this change clears it)');
    return `
            <div class="rac-makeup">
                <p class="rac-makeup-lead">${_esc(leadText)}</p>
                <div class="rac-makeup-panes${isAdd ? ' rac-makeup-single' : ''}">${panes}</div>
            </div>`;
}

function _renderPayload(toolName, input, context) {
    const makeup = _makeupContext(toolName, context);
    if (makeup) return _renderMakeup(makeup);
    const params = input || {};
    if (_FILE_MOD_TOOLS.includes(toolName)) {
        const filePath = params.path || params.file_path || params.filename || '';
        if (toolName === 'patch_file') {
            return `
                <div class="rac-file-head">
                    <i class="fa-solid fa-file-pen"></i>
                    <span class="rac-file-path">${_esc(filePath)}</span>
                </div>
                <div class="rac-diff">
                    <div class="rac-diff-del">- ${_esc(params.search || '')}</div>
                    <div class="rac-diff-add">+ ${_esc(params.replace || '')}</div>
                </div>`;
        }
        const content = String(params.content || '');
        const lines = content.split('\n');
        const preview = lines.slice(0, 15).join('\n');
        const more = lines.length > 15 ? `\n... (${lines.length - 15} more lines)` : '';
        return `
            <div class="rac-file-head">
                <i class="fa-solid fa-file-circle-plus"></i>
                <span class="rac-file-path">${_esc(filePath)}</span>
                <span class="rac-line-count">(${lines.length} lines)</span>
            </div>
            <pre class="rac-content-preview">${_esc(preview)}${_esc(more)}</pre>`;
    }
    let json;
    try { json = JSON.stringify(params, null, 2); } catch (_) { json = '{}'; }
    return `<pre class="rac-json">${_esc(json)}</pre>`;
}

// Approval-surface T2 (spec 2026-07-24 §2.2): the REMEMBER-MODIFIER row, which
// replaces T1-e1's three grant-scope buttons on a reach/egress card. The decision
// stays in the actions row ([Yes] [No] [Other]); this row only modifies what a Yes
// REMEMBERS. It is optional, single-select, and deselectable -- clicking the active
// toggle again clears it. There is deliberately NO "Allow once" button: once IS what
// a bare Yes means, and on a reach card its grant outlived the action it authorized
// (the approved run executes via approved_ids, skipping the gate, so is_granted never
// consumed the once-grant -- server-side rider B now drops that mint outright).
//
// The toggles carry .rac-btn-modifier and NOT .rac-btn-other: this row renders ABOVE
// the actions row, so a shared .rac-btn-other class made `querySelector('.rac-btn-other')`
// resolve to a scope button instead of the real Other button (the steer handler landed
// on "Allow once"). Same reason the row is NOT .rac-actions -- `_racSetState` targets
// the first .rac-actions and would swap the wrong row.
//
// Labels are STATIC literals (no untrusted data) so the template is injection-free.
// aria-pressed carries the toggle state for screen readers; the paired check glyph
// (revealed by CSS on the pressed state) keeps the selection from being colour-only.
//
// THE HINT LINE (2026-07-26). "Remember: [This session] [For project]" reads as
// remembering the DECISION; it remembers the LOCATION -- and what that buys is not the
// same thing in every mode. In Ask First its only visible effect is calmer wording on
// the next card; in an auto mode it is the difference between the agent stopping at a
// reach card and proceeding here without stopping at all. A row whose consequence
// swings that far by mode cannot leave the consequence unstated, so the hint is
// PERSISTENT (not a tooltip, not a hover) and carries the load-bearing sentences itself.
//
// The `title` carries ONLY the two footnotes (the A3 overseer's independent review of a
// promoted action; the session grant's lifetime). Those qualify the promise rather than
// being it, and content a user must read to consent never hides behind a hover.
// aria-describedby ties the hint to the row so the consequence is SPOKEN with the group,
// and its id is per-render -- two approval cards can be open at once.
function _renderModifierRow(cardId) {
    return `
            <div class="rac-modifier" role="group" aria-label="Remember this approval" aria-describedby="${cardId}-modifier-hint">
                <span class="rac-modifier-label">Remember:</span>
                <button type="button" class="rac-btn rac-btn-modifier" data-scope="session" aria-pressed="false"><i class="fa-solid fa-check rac-modifier-check" aria-hidden="true"></i>This session</button>
                <button type="button" class="rac-btn rac-btn-modifier" data-scope="project" aria-pressed="false"><i class="fa-solid fa-check rac-modifier-check" aria-hidden="true"></i>For project</button>
                <span class="rac-modifier-hint" id="${cardId}-modifier-hint" title="The A3 overseer can still independently review a promoted action. Session grants end with the session.">Grants the location. In Ask First you'll still be asked each time. In auto modes the agent can proceed here without stopping.</span>
            </div>`;
}

// Success-feedback copy (universal-ui-spec-completeness): a granted card collapses
// to a one-line confirmation NAMING the scope before it dismisses. "once" is absent
// on purpose -- the UI no longer offers it, so a confirmation for it would be dead copy.
const _SCOPE_CONFIRM = {
    session: 'Granted for this session',
    project: 'Remembered for this project',
};

// Where a remembered choice can be EDITED after the fact. The confirmation names the
// scope (what was remembered) and then names the durable surface that owns it, so the
// user is never told something was remembered without being told where it now lives.
//
// EM-DASH SWEEP 2026-07-26: was the fragment "— manage in Grants" -- the one swept
// string whose dash did structural work: it was the sentence boundary of a line
// assembled from two pieces (_racGrantConfirm), and that line sits in a role="status"
// region, so a bare removal would have ANNOUNCED "Granted for this session manage in
// Grants". The boundary moved into the concatenation; the pointer became its own
// sentence. The JOINED result is the contract -- a containment check on either half
// cannot see a run-on (tests/test_approval_card_modifier.js group 10 asserts it whole).
const _MANAGE_POINTER = 'Manage in Grants.';

// Rider A copy (spec §2.2): when a modifier was active at the click, No and Reviewer's
// Choice say plainly that nothing was remembered -- the pill was showing at decision
// time, and silence there is the consent mismatch this redesign exists to remove. TWO
// DISTINCT strings, because the two paths did different things: one declined, one ran.
// Conditional on purpose: a plain deny (no modifier) shows nothing, so the copy stays
// signal rather than standing noise.
// EM-DASH SWEEP 2026-07-26: both were dash-joined ("Denied this time — nothing was
// remembered."). The hand enumeration that opened this sweep MISSED the rc_accept line
// entirely, which is why its tripwire iterates these maps instead of listing them.
const _CLEARED_NOTE = {
    deny:      { text: 'Denied this time. Nothing was remembered.', icon: 'fa-circle-minus' },
    rc_accept: { text: 'Ran once. Nothing was remembered.', icon: 'fa-circle-check' },
};

/**
 * Render an approval card into the chat stream.
 * @param {object}      eventData -- { session_id, tool_use_id, tool_name, input,
 *   decision_reason, decision_resolved_path, decision_never_auto, decision_card_kind,
 *   a3_recommendation, a3_recommendation_reason, a3_recommendation_reviewer }
 *   (decision_* are Confinement T0's effect-not-command fields, spec 6.3;
 *   decision_card_kind "reach"|"egress"|"" is T1-e1's grant-card origin;
 *   a3_recommendation* are A3-R5's PRIVATE reviewer advisory -- "allow"|"card"|
 *   "refuse_recommend"|"" -- rendered to the user only, driving the Reviewer's Choice
 *   shortcut; absent/empty renders the card exactly as before R5;
 *   a3_reviewer_unavailable (A3-R6) is True only when review was EXPECTED but the consult
 *   failed after failover -> the subtle "Reviewer unavailable" hint; a deliberately-OFF
 *   reviewer sends False and the card renders clean, exactly as before)
 * @param {HTMLElement} container -- DOM element to append into
 */
export function renderApprovalCard(eventData, container) {
    if (!container) return;
    // toolsfirst S5: the plan card (plan-approval-card.js, loaded by handlers/approval.js).
    const planCard = eventData.decision_card_kind === 'plan' && window.PlanApprovalCard;
    if (planCard) { planCard.renderPlanCard(eventData, container); return; }
    const sessionId = eventData.session_id ?? '';
    const toolName = eventData.tool_name ?? 'tool';   // tool_name, NOT name
    const input = eventData.input ?? {};
    // T1-e1 T3/T4: confinement card ORIGIN -- "reach" | "egress" | "". Only a
    // reach or egress card grows the remember-modifier row (T2) -- a plain approval
    // has no grant to remember, so "" renders the decision row alone.
    const cardKind = eventData.decision_card_kind ?? '';
    const showModifier = cardKind === 'reach' || cardKind === 'egress';
    // A3-R5: the reviewer's private recommendation drives the Reviewer's Choice shortcut.
    // recAction is 'accept' (allow) | 'deny' (card/refuse) | null (no recommendation -> no button).
    const recVerdict = eventData.a3_recommendation ?? '';
    const recAction = _recMappedAction(recVerdict);
    const showRec = recAction !== null;
    const isAutoPause = eventData.auto_paused === true;
    const amc = (typeof window !== 'undefined' && window.HRAutoModeCopy) || null;
    const pauseHeading = (amc && amc.PAUSE_HEADING) || '';
    const pauseSubtitle = (amc && amc.PAUSE_SUBTITLE) || '';
    const cardTitle = (isAutoPause && pauseHeading) ? pauseHeading : 'Tool approval';
    const cardId = 'rac-' + (++_racSeq);

    // Rider 10 (batch-panel forward-compat): the card carries queryable class
    // metadata (card kind + never_auto flag) on its dataset so a later batch panel
    // can aggregate + class-filter these cards without a one-card-at-a-time
    // assumption. data-* attrs are _esc-guarded (attribute context).
    //
    // THE THIRD BUTTON'S LABEL (copy pass 2026-07-25): it read "No — do this instead",
    // which the product owner read aloud as the run-on "No do this instead" -- at this
    // size the em dash did not visually register, so the label parsed as one clause. A
    // label whose grammar is carried entirely by a dash is fragile across fonts, zoom,
    // and reduced vision. "Deny with instructions" needs no punctuation to parse, and
    // matches the history badge ("denied with instructions") word for word. (This note
    // was an HTML comment INSIDE the template until 2026-07-26, so it shipped as a
    // comment node in every rendered card. Authoring rationale belongs to the source,
    // not to the page.)
    const cardHtml = `
        <div id="${cardId}" class="rac-card${isAutoPause ? ' rac-card-autopause' : ''}" role="group" aria-label="${_esc(cardTitle)}" data-session-id="${_esc(sessionId)}" data-tool-use-id="${_esc(eventData.tool_use_id ?? '')}" data-card-kind="${_esc(cardKind)}" data-never-auto="${eventData.decision_never_auto ? '1' : '0'}" data-auto-pause="${isAutoPause ? '1' : '0'}">
            <div class="rac-title-bar">
                <i class="fa-solid fa-shield-halved rac-title-icon"></i>
                <span class="rac-title-text">${_esc(cardTitle)}</span>
                <span class="rac-tool-name">${_esc(toolName)}</span>
            </div>
            ${isAutoPause && pauseSubtitle ? `<div class="rac-autopause-banner" data-auto-pause-notice="1">${_esc(pauseSubtitle)}</div>` : ''}
            <div class="rac-payload${_makeupContext(toolName, eventData.context) ? ' rac-payload-makeup' : ''}">${_renderPayload(toolName, input, eventData.context)}</div>
            <div class="rac-steer" id="${cardId}-steer" style="display:none;">
                <input type="text" class="rac-steer-input" id="${cardId}-steer-text"
                       aria-label="The tool won't run. Tell the AI what to do instead."
                       placeholder="The tool won't run. Tell the AI what to do instead.">
            </div>
            ${showModifier ? _renderModifierRow(cardId) : ''}
            <div class="rac-actions">
                <button class="rac-btn rac-btn-yes">Yes</button>
                <button class="rac-btn rac-btn-no">No</button>
                <button class="rac-btn rac-btn-other" id="${cardId}-other-btn" aria-expanded="false">Deny with instructions</button>
                ${showRec ? `<button class="rac-btn rac-btn-rec" id="${cardId}-rec-btn">Reviewer’s Choice</button>` : ''}
            </div>
        </div>`;

    container.insertAdjacentHTML('beforeend', cardHtml);

    // N5: wire the action handlers post-insertion. cardId + sessionId are captured by
    // closure, so nothing is interpolated into an executable inline-handler string --
    // a sessionId bearing a quote can no longer break out of a JS string literal.
    const cardEl = document.getElementById(cardId);
    if (cardEl) {
        // Confinement T0 (spec 6.3): effect-not-command strip, above the payload
        // preview -- textContent-built DOM (lens 3), inserted after the string
        // template above so its content never round-trips through insertAdjacentHTML.
        const payloadEl = cardEl.querySelector('.rac-payload');
        if (payloadEl) {
            payloadEl.insertAdjacentElement('beforebegin', _renderEffectsStrip(eventData));
            // A shell call's lines above its whole command ("The model says", the background
            // note) and its held clock: approval-card-shell.js (resumed on a Yes below).
            window.ApprovalCardShell?.decorate?.(payloadEl, toolName, input, eventData.tool_use_id, document);
            // A3-R5: the recommendation strip sits BELOW the payload (the action is shown
            // first, then the reviewer's private take), above the steer + actions. Built as
            // textContent DOM (the reason is model-generated) so it never round-trips
            // through insertAdjacentHTML. Absent when there is no recommendation.
            const recStrip = _renderRecommendation(eventData);
            if (recStrip) payloadEl.insertAdjacentElement('afterend', recStrip);
            // A3-R6 (ADR-064 dec 4): when review was expected but the consult failed, the
            // card has no recommendation strip -- surface a subtle "Reviewer unavailable"
            // hint in its place. Mutually exclusive with the recommendation (a failed
            // consult yields no verdict), so only one of the two ever renders.
            const hint = _renderUnavailableHint(eventData);
            if (hint) payloadEl.insertAdjacentElement('afterend', hint);
        }
        const yesBtn = cardEl.querySelector('.rac-btn-yes');
        const noBtn = cardEl.querySelector('.rac-btn-no');
        // By DOM id, not by class: the id is unique by construction, so a future row
        // that also reuses .rac-btn-other can never shadow the real Other button again.
        const otherBtn = document.getElementById(cardId + '-other-btn');
        const recBtn = cardEl.querySelector('.rac-btn-rec');
        const steerInput = cardEl.querySelector('.rac-steer-input');

        // T2: the remember-modifier's selection lives HERE, in this render's closure --
        // deliberately not a module-level variable. Two approval cards can be open at
        // once (a parallel tool batch cards each call), and each owns its own choice;
        // one shared variable would let the second card's pill silently decide the first
        // card's grant. The DOM's aria-pressed mirrors this value; this value is the truth.
        const modifierBtns = cardEl.querySelectorAll('.rac-btn-modifier');
        let activeModifier = null;
        const setModifier = (scope) => {
            activeModifier = scope;
            modifierBtns.forEach((b) => {
                b.setAttribute('aria-pressed', b.getAttribute('data-scope') === scope ? 'true' : 'false');
            });
        };
        modifierBtns.forEach((b) => {
            b.addEventListener('click', () => {
                const scope = b.getAttribute('data-scope');
                // Single-select AND deselectable: re-clicking the active toggle clears it,
                // so "remember this" is always revocable before the decision is made.
                setModifier(activeModifier === scope ? null : scope);
            });
        });
        // Rider A (spec §2.2): No has no grant path for a modifier to ride, so the pill is
        // cleared BEFORE dispatch rather than silently ignored -- and only if one WAS active
        // does the dismissal say so. Deny-memory is a future deny-store slice, not this one.
        const clearForDismissal = () => {
            const had = activeModifier !== null;
            setModifier(null);
            return had;
        };

        if (yesBtn) yesBtn.addEventListener('click', () => window._racAccept(cardId, sessionId, activeModifier));
        if (noBtn) {
            noBtn.addEventListener('click', () => {
                const had = clearForDismissal();
                window._racDeny(cardId, sessionId, had ? _CLEARED_NOTE.deny : null);
            });
        }
        if (otherBtn) otherBtn.addEventListener('click', () => window._racOther(cardId, sessionId));
        // A3-R5: Reviewer's Choice applies the private recommendation CLIENT-SIDE (no new
        // backend action) -- allow -> the accept path, card/refuse -> the existing deny path.
        // aria-label names the concrete action for screen readers.
        if (recBtn) {
            recBtn.setAttribute(
                'aria-label',
                recAction === 'accept'
                    ? 'Reviewer’s Choice: accept and run this action'
                    : 'Reviewer’s Choice: deny and skip this action',
            );
            recBtn.addEventListener('click', () => {
                // Rider A again: the modifier belongs to the EXPLICIT Yes. Reviewer's Choice
                // applies the reviewer's plain accept/deny, so it clears the pill first and
                // then names what it did -- "Ran once" on the accept arm, the deny copy on
                // the deny arm (that arm IS the No path).
                const had = clearForDismissal();
                if (recAction === 'accept') {
                    window._racAccept(cardId, sessionId, null, had ? _CLEARED_NOTE.rc_accept : null);
                } else {
                    window._racDeny(cardId, sessionId, had ? _CLEARED_NOTE.deny : null);
                }
            });
        }
        if (steerInput) {
            steerInput.addEventListener('keydown', (event) => {
                if (event.key === 'Enter') window._racSteerSubmit(cardId, sessionId);
            });
        }
    }
    if (window.ScrollManager) window.ScrollManager.onContentAdded();
}

async function _racResolve(cardId, sessionId, action, steerText, grantScope, dismissNote) {
    const card = document.getElementById(cardId);
    if (!card) return;
    _racSetState(card, 'loading');
    try {
        const body = { session_id: sessionId, action };
        if (action === 'steer') body.steer_text = steerText || '';
        // T2: a modifier-bearing Accept carries grant_scope (session|project) on the
        // UNCHANGED wire contract. A bare Yes omits the key entirely -- that omission
        // IS "just this once". The route still validates; an unknown value is dropped
        // server-side, and a reach+"once" is dropped at the mint (spec rider B).
        if (grantScope) body.grant_scope = grantScope;
        const res = await fetch(_APPROVE_ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        // /approve returns 200 { resolved: bool }. resolved:false means no pending
        // approval matched (stale / double-resolve / wrong id) -- the agent is NOT
        // waiting on this card, so do NOT dismiss it as success. Only resolved:true
        // removes the card.
        let resolved = false;
        if (res.ok) {
            try { resolved = (await res.json()).resolved === true; } catch (_) { resolved = false; }
        }
        // liveout-a: the command runs from this Yes, so its card's clock starts now.
        if (resolved && action === 'accept') window.ToolCardTitle?.resumeAfterApproval?.(document, card.getAttribute('data-tool-use-id'));
        if (resolved && grantScope) {
            _racGrantConfirm(card, grantScope);   // one-line scope confirmation, then dismiss
            // The active-grants indicator increments visibly (views over canonical
            // state -- it re-fetches, never trusts a local delta).
            if (window.ActiveGrantsIndicator && typeof window.ActiveGrantsIndicator.refresh === 'function') {
                window.ActiveGrantsIndicator.refresh();
            }
        } else if (resolved && dismissNote) {
            // Rider A: the card resolved WITHOUT remembering anything, and a modifier was
            // showing when the user clicked. Say so before dismissing.
            _racDismissNote(card, dismissNote);
        } else {
            _racSetState(card, resolved ? 'done' : (res.ok ? 'expired' : 'error'));
        }
    } catch (err) {
        console.error('[ApprovalCard] resolve error:', err);
        _racSetState(card, 'error');
    }
}

// Collapse a resolved card to a one-line status, then dismiss. Shared by the grant
// confirmation and the rider-A dismissal note so both read as the same affordance:
// the modifier row goes first (its choice has been applied or discarded -- either way
// it is no longer an input), then the actions row becomes the sentence.
function _racCollapseToStatus(card, iconClass) {
    const modifierRow = card.querySelector('.rac-modifier');
    if (modifierRow) modifierRow.remove();
    const actions = card.querySelector('.rac-actions');
    if (!actions) return null;
    actions.innerHTML = '';
    const span = document.createElement('span');
    span.className = 'rac-status';
    // role="status" gives the confirmation an implicit aria-live=polite region, so the
    // outcome is ANNOUNCED and not only shown (the card self-dismisses in 1.5s).
    span.setAttribute('role', 'status');
    const icon = document.createElement('i');
    icon.className = 'fa-solid ' + iconClass;
    icon.setAttribute('aria-hidden', 'true');
    span.appendChild(icon);
    actions.appendChild(span);
    setTimeout(() => card.remove(), 1500);
    return span;
}

// A granted card: name the scope that was remembered, then point at where it can be
// edited. Both halves are load-bearing -- the scope answers "what did I just agree to",
// the pointer answers "and how do I take it back".
function _racGrantConfirm(card, scope) {
    const span = _racCollapseToStatus(card, 'fa-circle-check');
    if (!span) return;
    // textContent throughout -- static map values, but built as text by habit (lens 3).
    // The '. ' is the SENTENCE BOUNDARY this line used to get from _MANAGE_POINTER's em
    // dash (swept 2026-07-26). It lives at the concatenation point rather than inside
    // either half, because neither half owns it: the scope copy is also correct as a
    // standalone claim, and the pointer is also correct as a standalone instruction.
    span.appendChild(document.createTextNode(' ' + (_SCOPE_CONFIRM[scope] || 'Granted') + '. '));
    const manage = document.createElement('span');
    manage.className = 'rac-manage-hint';
    manage.textContent = _MANAGE_POINTER;
    span.appendChild(manage);
}

// A card that resolved WITHOUT remembering anything while a modifier was showing.
function _racDismissNote(card, note) {
    const span = _racCollapseToStatus(card, (note && note.icon) || 'fa-circle-minus');
    if (!span) return;
    span.appendChild(document.createTextNode(' ' + ((note && note.text) || '')));
}

// The accept path carries BOTH optional riders: `scope` is the remember-modifier the
// user left active on an explicit Yes; `note` is the rider-A dismissal copy for a
// Reviewer's-Choice accept that discarded one. They are mutually exclusive by
// construction -- a path that remembers never says nothing was remembered.
window._racAccept = function (cardId, sessionId, scope, note) {
    _racResolve(cardId, sessionId, 'accept', null, scope || null, note || null);
};
window._racDeny = function (cardId, sessionId, note) {
    _racResolve(cardId, sessionId, 'deny', null, null, note || null);
};
window._racSteerSubmit = function (cardId, sessionId) {
    const input = document.getElementById(cardId + '-steer-text');
    const text = input ? input.value.trim() : '';
    if (!text) {
        // Empty steer must NEVER POST (an empty steer_text would resolve the turn
        // with no instruction). Keep the card open, refocus, and flash a hint --
        // mirrors question-card.js's empty-submit handling.
        if (input) input.focus();
        const card = document.getElementById(cardId);
        const actions = card ? card.querySelector('.rac-actions') : null;
        if (actions && !actions.querySelector('.rac-hint')) {
            const hint = document.createElement('span');
            hint.className = 'rac-hint';
            hint.textContent = 'Type your instructions';
            actions.prepend(hint);
            setTimeout(() => hint.remove(), 3000);
        }
        return;
    }
    _racResolve(cardId, sessionId, 'steer', text);
};
window._racOther = function (cardId, sessionId) {
    // First click reveals the steer input: relabel "Other" -> "Send" (the second
    // action now reads as a submit, not a re-open), expose aria-expanded, and
    // focus the input. A filled input + Enter or a second "Send" click submits.
    const wrap = document.getElementById(cardId + '-steer');
    const input = document.getElementById(cardId + '-steer-text');
    const btn = document.getElementById(cardId + '-other-btn');
    if (wrap && wrap.style.display === 'none') {
        wrap.style.display = '';
        if (btn) {
            btn.textContent = 'Send';
            btn.setAttribute('aria-expanded', 'true');
        }
        if (input) input.focus();
        return;
    }
    window._racSteerSubmit(cardId, sessionId);
};

function _racSetState(card, state) {
    const actions = card.querySelector('.rac-actions');
    if (state === 'loading') {
        if (actions) actions.innerHTML = '<span class="rac-status"><i class="fa-solid fa-circle-notch fa-spin"></i> Resolving...</span>';
        return;
    }
    if (state === 'done') { card.remove(); return; }
    if (state === 'expired' && actions) {
        actions.innerHTML = '<span class="rac-status rac-status-error"><i class="fa-solid fa-clock-rotate-left"></i> Already resolved or expired</span>';
        return;
    }
    if (state === 'error' && actions) {
        actions.innerHTML = '<span class="rac-status rac-status-error"><i class="fa-solid fa-exclamation-triangle"></i> Failed -- try again</span>';
    }
}

window.RebuildApprovalCard = { renderApprovalCard };
