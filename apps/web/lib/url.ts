// Outside addresses Kestrel stored from a source (a version's official text, a member's website, a
// hearing agenda) and puts in a link or an image (K-319, decision 0392). A source can send a
// relative path, raw spaces ("HB1772 INT.PDF"), or a `javascript:` address; only a whole http or
// https address goes on the page, written the way the browser sends it.

/**
 * `raw` as an absolute http or https address with its spaces and other unsafe characters
 * percent-encoded, or null when it is empty, relative, unparseable, or uses any other scheme
 * (`javascript:`, `data:`, `mailto:`). The caller leaves the link or image out on null.
 */
export function safeExternalUrl(raw: string | null | undefined): string | null {
  if (typeof raw !== "string") return null;
  const s = raw.trim();
  if (!s) return null;
  let url: URL;
  try {
    url = new URL(s);
  } catch {
    return null;
  }
  return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
}
