// js/components/a3-disable-copy.js
//
// User-facing copy for the A3 overseer DISABLE-consent flow (A3-R1): the
// bypass-grade modal a user must clear before turning the overseer OFF. It
// mirrors the BYPASS consent contract -- turning off a standing safety layer is
// a deliberate, disclosed act, so it carries the same friction as entering bypass.
//
// This module holds ONLY strings. The modal component imports these constants; no
// behavior lives here. One place to review/revise the wording without touching the
// component that renders it.
//
// Copy contract encoded below (the A3-R1 directive):
//   - states the hard floor stays ON and LOCKED regardless,
//   - states the review is BEST-EFFORT and NOT a guarantee (ADR-058 honesty copy),
//   - carries the LA hint verbatim in spirit: saving tokens costs security,
//   - the user types a confirm phrase so consent is deliberate,
//   - Cancel is the safe default (the modal focuses it).
//
// Tone: plain, direct, second person, sentence case, no exclamation marks.
// ASCII only (the Windows cp1252 console cannot render wider glyphs).

// Modal heading -- names the action and signals it removes a standing safeguard.
export const A3_DISABLE_TITLE = 'Turning the overseer off removes a protection';

// Modal body, one entry per paragraph. In order: what turning it off costs, the
// token/security trade-off (the LA hint), and the guarantee that survives.
//
// R4b register pass. The four PINNED CONTENT POINTS are unchanged and every one of
// them is still stated in these words -- the locked hard floor, best-effort, save
// tokens, less security. What changed is everything around them: the opener defined
// the feature a second time on a screen the user reached by clicking its own switch,
// "auto-run" is retired vocabulary (register lock 2), and the third paragraph named
// two internal rule families ("secret-path protection", "system-root refusal") at a
// reader who has never seen either phrase.
export const A3_DISABLE_BODY = [
  'Turning the overseer off removes that second reading from every mode. Nothing '
    + 'else on this page changes.',
  'Turning it off will save tokens. It also buys you less security. The overseer\'s '
    + 'review is best-effort -- caution added on top, never the thing that keeps you '
    + 'safe.',
  'The locked hard floor stays on. Secret files and system folders are refused in '
    + 'every mode, and turning the overseer off does not touch that.',
];

// The phrase the user must type to confirm. Compared against A3_DISABLE_CONFIRM_WORD
// by the modal; the confirm control stays disabled until they match. Must equal the
// server-disclosed A3_DISABLE_CONSENT_WORD ("disable overseer").
export const A3_DISABLE_CONFIRM_INSTRUCTION = 'To confirm, type the phrase disable overseer below.';
export const A3_DISABLE_CONFIRM_WORD = 'disable overseer';

// Dismiss control -- closing the modal this way changes nothing (the safe default).
export const A3_DISABLE_CANCEL_LABEL = 'Keep the overseer on';

// Confirm control -- disabled until the typed phrase matches A3_DISABLE_CONFIRM_WORD.
export const A3_DISABLE_CONFIRM_LABEL = 'Turn off the overseer';
