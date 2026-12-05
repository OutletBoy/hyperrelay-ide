/**
 * history-join.js -- toolsfirst S4: one answer split by delivered notes draws as one.
 *
 * When the server tells the AI something mid-answer (S1's notes: a background task
 * ended, the to-do list changed), the running answer is saved in two entries: its part
 * so far is sealed, the notes are saved after it as a hidden row, and the answer goes
 * on in a new entry (server/routes/chat_history_writer._seal_answer_part). The seal
 * records where it goes on: ``continued_in`` = the new entry's id. A person's steer
 * seals the same way, but their words sit between the two parts -- and the person's
 * words between keep two answers, as they were read.
 *
 * joinNoteSplits(history) -> the entries to draw: an answer whose ``continued_in``
 * names the next answer of the same speaker, with only hidden rows between, is drawn
 * as one entry -- the parts in order, under the LAST part's id and fields (where the
 * answer ended: its stop reason, Continue, revert anchor). Old chats carry no marker
 * and draw as today. The saved file is never changed; this is drawing only.
 *
 * Guide: docs/Master-Project-Guide/frontend/history-poller.md ("The note-split join").
 */

// Rows the chat never draws (history-poller.js skips them): they never part an answer.
const HIDDEN_ROLES = new Set(['ide_event', 'fork_provenance']);

function isPerson(msg) {
    return !!msg && (msg.sender === 'User' || msg.role === 'user');
}

function isAnswer(msg) {
    return !!msg && typeof msg === 'object' && !isPerson(msg)
        && !HIDDEN_ROLES.has(msg.role) && msg.role !== 'error' && msg.role !== 'system';
}

function speaker(msg) {
    return String(msg.sender || msg.author || msg.agent_id || '');
}

export function joinNoteSplits(history) {
    if (!Array.isArray(history)) return history;
    const out = [];
    let open = null;   // {at: index in out, entry, next: the id it goes on in}
    for (const msg of history) {
        if (open && isAnswer(msg) && msg.id === open.next && Array.isArray(msg.content)
                && speaker(msg) === speaker(open.entry)) {
            // Every field but content comes from the LAST part (stop reason, Continue, revert
            // anchor). If the model changed between the parts, the header names the second
            // model only -- accepted: a mid-answer switch is rare and the rows still say it.
            const joined = Object.assign({}, msg, { content: open.entry.content.concat(msg.content) });
            out[open.at] = joined;
            open = typeof joined.continued_in === 'string' && joined.continued_in
                ? { at: open.at, entry: joined, next: joined.continued_in } : null;
            continue;
        }
        out.push(msg);
        if (msg && typeof msg === 'object' && HIDDEN_ROLES.has(msg.role)) continue;
        open = (isAnswer(msg) && Array.isArray(msg.content)
                && typeof msg.continued_in === 'string' && msg.continued_in)
            ? { at: out.length - 1, entry: msg, next: msg.continued_in } : null;
    }
    return out;
}
