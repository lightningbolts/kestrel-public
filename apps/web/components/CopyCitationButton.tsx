"use client";
// A quiet Copy citation button for public Bill and Vote pages (K-915; T14 item 3). Distinct from
// the assistant's icon CopyButton: it writes a lobbyist- and lawyer-ready citation as text/plain
// and, where the browser supports it, text/html, then says "Citation copied" in the page toast.
// No icon or decoration (design spec section 2).
import { useState } from "react";
import { showToast } from "./Toast";

export type Citation = {
  /** The legislature's name, such as Washington or Congress. */
  jurisdiction: string;
  session?: string | null;
  /** The bill number or the vote's short label. */
  label: string;
  title?: string | null;
  /** A bill's newest version label when one is stored. */
  versionLabel?: string | null;
  /** The bill's stage, or the vote's result and tally. */
  status?: string | null;
  /** The official text or source address, when known. */
  source?: string | null;
  /** The page's canonical address. */
  url: string;
};

export type CitationClipboard = {
  write?: (items: unknown[]) => Promise<void>;
  writeText?: (text: string) => Promise<void>;
};

type ClipboardItemCtor = new (items: Record<string, Blob>) => unknown;

function sentence(value: string): string {
  const text = value.trim();
  if (!text) return "";
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

/**
 * An official source address with its raw characters (a space in "Session Laws", say) escaped, while
 * keeping escapes an address already carries: `new URL` normalizes spaces without turning `%20`
 * into `%2520` (K-946).
 */
export function citationSourceUrl(raw: string): string {
  const value = raw.trim();
  if (!value) return "";
  try {
    return new URL(value).href;
  } catch {
    return value.replace(/ /g, "%20");
  }
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** The plain-text and HTML forms of one citation. */
export function formatCitation(citation: Citation): { text: string; html: string } {
  const place = [citation.jurisdiction, citation.session].filter((v): v is string => Boolean(v && v.trim())).join(", ");
  const item = `${citation.label}${citation.title ? `, ${citation.title}` : ""}${citation.versionLabel ? ` (${citation.versionLabel})` : ""}`;
  const status = citation.status?.trim() ?? "";
  const source = citationSourceUrl(citation.source ?? "");
  const url = citation.url.trim();
  const text = [
    place ? `${place}: ${sentence(item)}` : sentence(item),
    status ? sentence(status) : "",
    source ? sentence(`Official source: ${source}`) : "",
    `Canonical: ${url}`,
  ]
    .filter(Boolean)
    .join(" ");

  const itemHtml = `${escapeHtml(citation.label)}${citation.versionLabel ? ` (${escapeHtml(citation.versionLabel)})` : ""}`;
  const titleHtml = citation.title ? `, ${escapeHtml(citation.title)}` : "";
  const placeHtml = place ? ` ${escapeHtml(sentence(place))}` : "";
  const statusHtml = status ? ` ${escapeHtml(sentence(status))}` : "";
  const sourceHtml = source ? `<br>Official source: <a href="${escapeHtml(source)}">${escapeHtml(source)}</a>` : "";
  const html =
    `<p><strong>${itemHtml}</strong>${titleHtml}.${placeHtml}${statusHtml}</p>` +
    `<p>Canonical: <a href="${escapeHtml(url)}">${escapeHtml(url)}</a>${sourceHtml}</p>`;
  return { text, html };
}

/**
 * Write a citation to the clipboard: rich text/plain + text/html when ClipboardItem and
 * clipboard.write are available, else plain text with writeText. Returns whether it copied.
 */
export async function copyCitation(
  citation: Citation,
  clip: CitationClipboard | null | undefined = typeof navigator === "undefined" ? undefined : (navigator.clipboard as unknown as CitationClipboard | undefined),
  ItemCtor: ClipboardItemCtor | undefined = typeof ClipboardItem === "undefined" ? undefined : (ClipboardItem as unknown as ClipboardItemCtor),
): Promise<boolean> {
  const { text, html } = formatCitation(citation);
  if (clip?.write && ItemCtor) {
    try {
      await clip.write([
        new ItemCtor({
          "text/plain": new Blob([text], { type: "text/plain" }),
          "text/html": new Blob([html], { type: "text/html" }),
        }),
      ]);
      return true;
    } catch {
      // A browser that refuses rich clipboard writes still gets the plain-text path below.
    }
  }
  if (clip?.writeText) {
    try {
      await clip.writeText(text);
      return true;
    } catch {
      return false;
    }
  }
  return false;
}

export function CopyCitationButton({ citation }: { citation: Citation }) {
  const { text } = formatCitation(citation);
  // The text shows when the browser refuses the clipboard, so it can be selected by hand (K-953).
  const [refused, setRefused] = useState(false);
  return (
    <>
      <button
        type="button"
        className="btn js-only"
        onClick={async () => {
          const copied = await copyCitation(citation);
          if (copied) showToast("Citation copied");
          else showToast("Could not copy citation");
          setRefused(!copied);
        }}
      >
        Copy citation
      </button>
      <details className="citation-fallback" open={refused}>
        <summary>Citation</summary>
        <p className="note">{text}</p>
      </details>
    </>
  );
}
