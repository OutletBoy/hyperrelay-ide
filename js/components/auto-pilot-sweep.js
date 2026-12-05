/**
 * auto-pilot-sweep.js -- the 2 s rescue sweep for auto-pilot cards that rendered after its scan.
 *
 * Moved out of bootstrap.js (stopall-e fix round 1). Its first-load gate there read window.isFirstLoad,
 * which nothing ever set false, so the sweep never ran. The gate is now the flag the history poller
 * clears after its first paint (state.isFirstLoad). And it is a RESCUE: it runs only an answer that
 * auto-pilot already scanned on this page (window.processedMsgIds) and whose cards rendered late --
 * never an answer the page only painted (a reload, a chat switch, a revert's repaint), so no card runs
 * on its own after a reload (Phase 31). A stopped answer, or one while new work for the chat is on its
 * way, is held by the stop controller (sweepHeld).
 *
 * bootstrap.js calls window.HRAutoPilotSweep.tick() every SWEEP_MS.
 * Guide: docs/Master-Project-Guide/frontend/auto-pilot.md
 * Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md
 */
import { state } from '../core/state.js';
import { stopController } from '../features/streaming/stop-controller.js';

export const SWEEP_MS = 2000;
/** The same answer is not swept again within this (auto-pilot is still running its cards). */
const DEBOUNCE_MS = 3000;
/** A card auto-pilot has not run yet, with its button still pressable. */
const PENDING = [
    '.patch-card:not([data-auto-executed]):not([data-failed]) .apply-patch-btn:not([disabled])',
    '.file-block:not([data-auto-executed]) .save-btn:not([disabled])',
    '.file-widget:not([data-auto-executed]) .save-file-btn:not([disabled])',
    '.my-4.bg-gray-900:not([data-auto-executed]) button[onclick^="runTerminalCommand"]:not([disabled])',
    '.tool-widget:not([data-auto-executed]) .tool-execute-btn:not([disabled])',
].join(', ');

export function createSweep(env = {}) {
    const win = () => env.window || window;
    const doc = () => env.document || document;
    const now = env.now || Date.now;

    /** One pass. Returns the id of the answer handed back to auto-pilot, or null. */
    function tick() {
        const w = win();
        if (w.interactionMode !== 'auto' && w.interactionMode !== 'semiauto') return null;
        if (state.isFirstLoad) return null;                     // the history is still painting
        const answers = doc().querySelectorAll('.ai-message');
        const last = answers.length ? answers[answers.length - 1] : null;
        const id = last ? last.getAttribute('data-msg-id') : null;
        if (!id || !(w.processedMsgIds && w.processedMsgIds.has(id))) return null;
        if (stopController.sweepHeld(last)) return null;
        const at = now();
        const swept = Number(last.getAttribute('data-last-sweep'));
        if (swept && at - swept < DEBOUNCE_MS) return null;
        if (!last.querySelector(PENDING)) return null;
        last.setAttribute('data-last-sweep', String(at));
        console.log('[Auto-Pilot Sweep] cards rendered after the scan of ' + id + '; running auto-pilot on them');
        if (typeof w.runAutoPilot === 'function') w.runAutoPilot(id);
        return id;
    }

    return { tick };
}

/** The page's one sweep. */
export const autoPilotSweep = createSweep();
if (typeof window !== 'undefined') window.HRAutoPilotSweep = autoPilotSweep;
