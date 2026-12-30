// The sitemap protocol's two documents (sitemaps.org/protocol.html), as text.
import type { SitemapEntry } from "@/lib/data/sitemap";

const NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"';
const HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n';
const ESCAPES: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" };
const escape = (s: string) => s.replace(/[&<>"']/g, (c) => ESCAPES[c]!);

export function indexXml(base: string, names: readonly string[]): string {
  return `${HEAD}<sitemapindex ${NS}>\n${names.map((n) => `<sitemap><loc>${escape(`${base}/sitemaps/${n}`)}</loc></sitemap>\n`).join("")}</sitemapindex>\n`;
}

export function urlsetXml(base: string, entries: readonly SitemapEntry[]): string {
  const url = ([path, lastmod]: SitemapEntry) =>
    `<url><loc>${escape(base + path)}</loc>${lastmod ? `<lastmod>${lastmod}</lastmod>` : ""}</url>\n`;
  return `${HEAD}<urlset ${NS}>\n${entries.map(url).join("")}</urlset>\n`;
}

export const xmlResponse = (body: string) =>
  new Response(body, { headers: { "content-type": "application/xml; charset=utf-8", "cache-control": "public, max-age=3600" } });

/** No list, kept or fresh: a crawler that is told to come back keeps the copy it has. */
export const xmlUnavailable = () =>
  new Response("The sitemap is not available. Please try again later.\n", {
    status: 503,
    headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store", "retry-after": "3600" },
  });
