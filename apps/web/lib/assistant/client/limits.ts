// One step number for both paths (K-769): a turn on the reader's own key and a turn on Chrome's
// built-in model may each take up to 500 steps. It lives in the client folder so the browser's turn
// reader, the server's loop, the history cap, and the on-device loop share it without importing one
// another. Time, query, and cost caps are unchanged and stay in their own modules.
export const ASSISTANT_MAX_STEPS = 500;
