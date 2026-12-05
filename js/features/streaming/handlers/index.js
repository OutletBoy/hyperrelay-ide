/**
 * Barrel re-export for all streaming event handler modules.
 *
 * Consumers import from this index rather than referencing individual
 * handler files directly, so internal file layout changes stay transparent
 * to callers (stream controller, dispatcher, etc.).
 *
 * Handler coverage: all 23 named callbacks from sendMessageStreaming,
 * partitioned across 11 handler files + 1 subdirectory module.
 */

export { heartbeatHandler } from './heartbeat.js';
export { errorHandler } from './error.js';
export { handoffHandler } from './handoff.js';
export { checkpointHandlers } from './checkpoint.js';
export { textHandler, progressHandlers } from './text-stream.js';
export { thoughtHandlers } from './thought-stream.js';
export { webSearchHandlers } from './web-search.js';
export { stagingFlushHandler } from './staging-flush.js';
export { approvalHandler } from './approval.js';
export { sessionStartHandler, agentDoneHandler, doneHandler, agentSwapHandler } from './session-lifecycle.js';
export { toolStartHandler, toolDeltaHandler, toolEndHandler } from './tool-execution.js';
export { toolResultHandler } from './tool-execution/result.js';
export { userQuestionHandler } from './user-question.js';
export { refusalHandler } from './refusal.js';
export { keyPoolHandlers } from './key-pool.js';
