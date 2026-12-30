// What the Markdown renderer lets through (K-213, decision 0302). A link may go only to a web
// page, an email address, or a page on Kestrel itself; anything else (javascript:, data:,
// vbscript:, file:, a protocol-relative //host) is dropped and its words stay as plain text.

const ALLOWED = new Set(["http:", "https:", "mailto:"]);

/** The link target to use, or null when the target is not safe to follow. */
export function safeHref(raw: string | null | undefined): string | null {
  if (!raw) return null;
  // Browsers ignore control characters and spaces inside a scheme ("java\tscript:"), so the
  // check reads the target with them taken out.
  const href = decodeEntities(raw).replace(/[\u0000-\u0020\u007f-\u009f]/g, "");
  if (!href) return null;
  if (href.startsWith("/")) return href.startsWith("//") || href.startsWith("/\\") ? null : href;
  if (href.startsWith("#")) return href;
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(href);
  if (!scheme) return null;
  return ALLOWED.has(scheme[1]!.toLowerCase() + ":") ? href : null;
}

/** True for a link that leaves Kestrel, which opens with no referrer and no link credit. */
export function isExternal(href: string): boolean {
  return /^https?:/i.test(href);
}

const NAMED: Record<string, string> = {
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  nbsp: " ",
  copy: "©",
  reg: "®",
  sect: "§",
  para: "¶",
  mdash: "—",
  ndash: "–",
  hellip: "…",
  lsquo: "‘",
  rsquo: "’",
  ldquo: "“",
  rdquo: "”",
  bull: "•",
  middot: "·",
  deg: "°",
  plusmn: "±",
  times: "×",
  frac12: "½",
};

/**
 * Markdown lets a writer type an entity (`&amp;`, `&#167;`). The renderer hands text to React,
 * which escapes it, so entities are turned into their characters here; an unknown one stays as
 * typed. Nothing here can make markup: the result is only ever a text node.
 */
export function decodeEntities(s: string): string {
  if (!s.includes("&")) return s;
  return s.replace(/&(#x[0-9a-f]{1,6}|#[0-9]{1,7}|[a-z][a-z0-9]{1,31});/gi, (whole, body: string) => {
    if (body[0] === "#") {
      const code = body[1] === "x" || body[1] === "X" ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
      if (!Number.isFinite(code) || code <= 0 || code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff)) return "�";
      return String.fromCodePoint(code);
    }
    return NAMED[body.toLowerCase()] ?? whole;
  });
}
