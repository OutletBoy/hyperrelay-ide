// js/components/bypass-consent-copy.js
//
// User-facing copy for the BYPASS-mode consent flow: the gate modal that
// a user must clear before entering true auto-approve (the assistant runs
// tools without per-action approval), plus the persistent badge shown for
// as long as bypass mode stays active.
//
// This module holds ONLY strings. The modal component and the badge
// component import these constants; no behavior lives here. Keeping the
// wording in one place lets copy be reviewed and revised without touching
// the components that render it.
//
// Copy contract encoded below:
//   - The modal states the concrete capability being granted, the limits
//     that survive, the honest boundary the sandbox cannot cover, and the
//     one-click way back out.
//   - The user types a confirmation word so consent is deliberate.
//   - The badge stays visible while active and is itself the exit control.
//
// Tone: plain, direct, second person, sentence case, no exclamation marks.
// ASCII only (the Windows cp1252 console cannot render wider glyphs).

// Modal heading -- names the mode and signals that it carries added risk.
export const BYPASS_MODAL_TITLE = 'Enable bypass mode -- higher risk';

// Modal body, one entry per paragraph. The four paragraphs cover, in order:
// the capability granted, the limits that still hold, the residual boundary,
// and how to leave.
export const BYPASS_MODAL_BODY = [
  'In bypass mode the assistant runs tools for you. It can execute code and '
    + 'shell commands that create, change, or delete files anywhere your '
    + 'account can reach, and it will not stop to ask before each action.',
  'Some limits stay in force. The most destructive operations, such as '
    + 'recursively erasing a directory tree, remain blocked. Adjustments to '
    + 'your security and feature-flag settings still require your explicit '
    + 'approval.',
  'Know the boundary. Because these commands run in a real terminal, they '
    + 'can reach your operating system and files that live outside this '
    + 'workspace. Turn this on only for a task you trust and intend to watch.',
  'Leaving is immediate. While bypass mode is active a "Bypass on" marker '
    + 'stays in view; select it whenever you want and you drop straight back '
    + 'to the standard mode that asks before every action.',
];

// The word the user must type to confirm. Compared against BYPASS_CONFIRM_WORD
// by the modal; the enable control stays disabled until they match.
export const BYPASS_CONFIRM_INSTRUCTION = 'To continue, type the word bypass below.';
export const BYPASS_CONFIRM_WORD = 'bypass';

// Dismiss control -- closing the modal this way changes nothing.
export const BYPASS_CANCEL_LABEL = 'Cancel';

// Confirm control -- disabled until the typed word matches BYPASS_CONFIRM_WORD.
export const BYPASS_ENABLE_LABEL = 'Enable bypass mode';

// Persistent badge shown for as long as bypass mode is active.
export const BYPASS_BADGE_LABEL = 'Bypass on';

// Accessible name for the badge, which doubles as the exit control.
export const BYPASS_BADGE_ARIA_LABEL = 'Turn off bypass mode and return to standard approvals';

// Hover text on the badge: what bypass means, plus the way out.
export const BYPASS_BADGE_TOOLTIP = 'Bypass mode is on, so the assistant acts without asking first; select this to turn it off.';
