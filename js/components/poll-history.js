// js/components/poll-history.js
// The chat-history entry file (T6.4c: extracted from index.html). js/app.js
// imports this path; inline onclick strings and other modules reach the
// functions below BY NAME on window, so this file publishes every one of
// them. pollhistmono (2026-09-25) moved the code into the modules behind it:
//   poll-history/fetch.js         pollHistory (fetch /api/history, indicators)
//   poll-history/render.js        renderHistory (incremental DOM sync + GC)
//   poll-history/widgets.js       initializeDynamicWidgets, scrollToBottom
//   poll-history/revert-modal.js  showRevertConfirmationModal
//   poll-history/time-travel.js   revert / edit / regenerate (legacy mode)
//   poll-history/agentic.js       runTerminalCommand, deleteFile, uploadImage
// tests/test_pollhistmono_globals.js pins the published names and their
// parameters against the pre-split file.

import { initializeDynamicWidgets, scrollToBottom } from './poll-history/widgets.js';
import { pollHistory } from './poll-history/fetch.js';
import { showRevertConfirmationModal } from './poll-history/revert-modal.js';
import { revertToMessage, executeRevert, editMessage, regenerateMessage, revertFromIndex } from './poll-history/time-travel.js';
import { uploadImage, runTerminalCommand, deleteFile } from './poll-history/agentic.js';

// ================================================================
// WINDOW EXPOSURE
// ================================================================
window.pollHistory = pollHistory;
window.scrollToBottom = scrollToBottom;
window.initializeDynamicWidgets = initializeDynamicWidgets;
window.uploadImage = uploadImage;
window.showRevertConfirmationModal = showRevertConfirmationModal;
window.revertToMessage = revertToMessage;
window.executeRevert = executeRevert;
window.editMessage = editMessage;
window.regenerateMessage = regenerateMessage;
window.revertFromIndex = revertFromIndex;
window.runTerminalCommand = runTerminalCommand;
window.deleteFile = deleteFile;

// ================================================================
// EXPORTS
// ================================================================
export { pollHistory };
