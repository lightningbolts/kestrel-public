// The drawer's scroll pin (K-737): a streamed answer keeps the view at its bottom while the reader is
// there, and never yanks the view when they have scrolled up to read.
const PIN_SLACK = 24;

/** True when the reader is within 24 px of the bottom of a scroller. */
export function atBottom(scrollTop: number, scrollHeight: number, clientHeight: number): boolean {
  return scrollHeight - scrollTop - clientHeight <= PIN_SLACK;
}

export function showJump(scrollTop: number, scrollHeight: number, clientHeight: number): boolean {
  return scrollHeight - scrollTop - clientHeight > 200;
}
