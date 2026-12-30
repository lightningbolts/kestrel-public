// Clickjacking protection (K-934, decision 0835): no other site may show Kestrel in a frame, except
// the link cards under /embed/, which are made for that (decision 0249). worker.ts applies this to
// every answer, so it also covers cached pages, redirects, and the middleware's own answers.

/** The two headers. lib/reports/serve.ts sends the same pair, for the in-page report viewer. */
export const FRAME_HEADERS = {
  "x-frame-options": "SAMEORIGIN",
  "content-security-policy": "frame-ancestors 'self'",
} as const;

/** True for the pages other sites may frame. */
export function isFrameable(pathname: string): boolean {
  return pathname.startsWith("/embed/");
}

/** The response with the framing headers for its path. A policy the route already set is kept. */
export function guardFrames(req: Request, res: Response): Response {
  if (isFrameable(new URL(req.url).pathname)) return res;
  const policy = res.headers.get("content-security-policy");
  const hasAncestors = policy !== null && /(^|[;,])\s*frame-ancestors\s/i.test(policy);
  if (hasAncestors && res.headers.has("x-frame-options")) return res;
  // A copy, because the headers of a redirect or of a cached page cannot be changed.
  const out = new Response(res.body, res);
  out.headers.set("x-frame-options", FRAME_HEADERS["x-frame-options"]);
  // Two policies both apply, so a second one adds to the route's own.
  if (!hasAncestors) out.headers.append("content-security-policy", FRAME_HEADERS["content-security-policy"]);
  return out;
}
