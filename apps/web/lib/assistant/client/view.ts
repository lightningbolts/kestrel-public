// What the drawer draws from a turn's events (K-737): one plain line per step, the answer with only
// the links a tool returned kept clickable, a Sources list, and the checks line. Pure, so every
// state can be drawn on the server in a test.
import { ASK_COPY, CHART_TOOL_LINES, fill, TOOL_LINES } from "./copy";
import { DIALOG_COPY } from "./dialog-copy";
import { PROPOSAL_COPY, PROPOSAL_TOOL_LINES } from "./proposal-copy";
import type { AssistantChecksView } from "./turn";

/** "Step 4 of 20". */
export function stepLine(step: number, maxSteps: number): string {
  return fill(ASK_COPY.step, { step, max: maxSteps });
}

/** "Proposed 3 actions", the one line a saved chat keeps for a card (K-739, decision 0728). */
export function proposalLine(count: number): string {
  return count === 1 ? PROPOSAL_COPY.proposed_one : fill(PROPOSAL_COPY.proposed, { count });
}

/** What one tool read, in plain words, refused when the turn's cap or the tool refused it. */
export function toolLine(name: string, ok: boolean): string {
  const line = TOOL_LINES[name] ?? PROPOSAL_TOOL_LINES[name] ?? CHART_TOOL_LINES[name] ?? ASK_COPY.tool_default;
  return ok ? line : fill(ASK_COPY.tool_refused, { line });
}

/** The kinds of line the one collapsed steps row draws, one icon each (K-795). */
export type StepKind = "search" | "read" | "count" | "refused";

export type StepRow = { text: string; kind: StepKind };

const STEP_MARKER = /^\s*Step\s+\d+\s+of\s+\d+\s*$/i;
const REFUSED = /^\s*Refused:\s*(.*?)\s*\.?\s*$/i;

/** "Step 4 of 500" is the old progress marker: kept in saved data, never drawn again (K-795). */
export function isStepMarker(line: string): boolean {
  return STEP_MARKER.test(line);
}

/** What a step line did, from the plain tool line copy.ts already writes. */
export function stepKind(line: string): StepKind {
  if (REFUSED.test(line)) return "refused";
  if (/^\s*(Searched|Compared)\b/i.test(line)) return "search";
  if (/^\s*(Counted|Ran)\b/i.test(line)) return "count";
  return "read";
}

/** A refused line keeps its plain words; the refused icon says the rest. */
export function stepText(line: string): string {
  const refused = REFUSED.exec(line);
  return (refused?.[1] ?? line).trim();
}

/** The lines the steps row shows: one per tool call, never the old "Step N of M" markers. */
export function stepRows(steps: readonly string[]): StepRow[] {
  return steps
    .filter((line) => !isStepMarker(line))
    .map((line) => ({ text: stepText(line), kind: stepKind(line) }));
}

/** "Worked through 4 steps", or "Working... 4 steps" while the turn runs. */
export function stepsSummary(count: number, running: boolean): string {
  if (running) {
    return count === 1 ? DIALOG_COPY.working_one : fill(DIALOG_COPY.working, { count });
  }
  if (count === 1) return DIALOG_COPY.worked_one;
  return fill(DIALOG_COPY.worked, { count });
}

/** The MCP cap's own line, recognised so the drawer can show its one cap state. */
export function isToolCapMessage(message: string | null | undefined): boolean {
  if (!message) return false;
  return /used today's .*Kestrel calls|daily (?:tool )?cap|plan allows .* a day|tool limit/i.test(message);
}

/** One address without a trailing slash. */
function normal(url: string): string {
  return url.replace(/\/+$/, "");
}

/** A Kestrel page: a same-site path, or the site's own origin, never `//host` and never a scheme. */
function isKestrelLink(href: string, origin: string): boolean {
  if (href.startsWith("/") && !href.startsWith("//")) return true;
  return origin.length > 0 && href.startsWith(`${origin}/`);
}

/** The addresses the checks flagged, so a link to one shows as plain text. */
function flagged(unverified: readonly string[], origin: string): Set<string> {
  return new Set(unverified.map((url) => normal(url.startsWith("/") ? `${origin}${url}` : url)));
}

function isFlagged(href: string, bad: Set<string>, origin: string): boolean {
  const absolute = href.startsWith("/") ? `${origin}${href}` : href;
  return bad.has(normal(absolute));
}

const MARKDOWN_LINK = /\[([^\]\n]*)\]\(\s*<?((?:[^()\s>]|\([^()\s]*\))+)>?\s*\)/g;
const BARE_URL = /(?<![(\[])\bhttps?:\/\/[^\s<>"')\]]+/g;

/**
 * The answer's Markdown with every link that is not a checked Kestrel page turned into its words.
 * A link is clickable only when it points at Kestrel (a path, or the site's own origin) and the
 * checks did not flag it; an outside address, a `javascript:` link, `//host`, and every flagged
 * page stay plain text.
 */
export function checkedAnswer(answer: string, checks: AssistantChecksView | null, origin: string): string {
  const bad = flagged(checks?.links.unverified ?? [], origin);
  const keep = (href: string) => isKestrelLink(href, origin) && !isFlagged(href, bad, origin);
  return answer
    .replace(MARKDOWN_LINK, (whole, label: string, href: string) => (keep(href) ? whole : label))
    .replace(BARE_URL, (url: string) => (keep(url) ? url : `\`${url}\``));
}

/** Complete only the draft tail. Marked already treats EOF as the end of a code fence. */
export function streamingAnswer(answer: string): string {
  const lines = answer.split("\n");
  if (lines.filter(line => /^ {0,3}(\x60{3,}|~~~)/.test(line)).length % 2) return answer;
  const last = lines.length - 1;
  const previous = lines[last - 1] ?? "";
  let tail = lines[last]!;
  // Hold the header until the separator has enough cells to establish the table.
  if (previous.includes("|") && /^[\s|:-]*$/.test(tail) &&
      !/^[\s|:-]+$/.test(previous) && !lines[last - 2]?.includes("|")) {
    const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|");
    if (cells(previous).length !== cells(tail).length || !cells(tail).every(cell => /^\s*:?-+:?\s*$/.test(cell))) {
      return lines.slice(0, -2).join("\n");
    }
  } else if (/^\s*\|/.test(tail) && !/^\s*\|/.test(previous)) return lines.slice(0, -1).join("\n");
  if (/^\s*(?:#{1,6}|[-*]|\x60{1,2})\s*$/.test(tail)) return lines.slice(0, -1).join("\n");
  tail = tail.replace(/!?\[([^\[\]]*)(?:\](?:\([^)]*)?)?$/, "$1");
  if ((tail.match(/\*\*/g)?.length ?? 0) % 2) {
    tail = tail.endsWith("**") ? tail.slice(0, -2) : tail.trimEnd().replace(/\*$/, "") + "**";
  }
  lines[last] = tail;
  return lines.join("\n");
}

/** Old chats saved paths as labels. Prefer the citation text, with a readable fallback. */
export function sourceLabel(href: string, label = ""): string {
  const path = href.replace(/^https?:\/\/[^/]+/, "").split(/[?#]/)[0]!;
  const text = label.trim().replace(/\*\*/g, "");
  const bill = /^\/bills\/[^/]+\/[^/]+\/([a-z]+)-(\d+\w*)/i.exec(path);
  const identifier = bill ? bill[1]!.toUpperCase() + " " + bill[2] : "";
  const rawId = /^[a-f0-9]{8}(?:[ -][a-f0-9]{4}){3}[ -][a-f0-9]{12}$/i;
  if (text && !rawId.test(text) && !/^(?:https?:|\/)/.test(text)) {
    return identifier && !text.includes(bill![2]!) ? identifier + " — " + text : text;
  }
  if (identifier) return identifier;
  const [, kind, slug] = path.split("/");
  const title = slug?.replace(/-/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  if (kind === "committees" && rawId.test(slug ?? "")) return "Committee";
  if (rawId.test(slug ?? "") && kind !== "votes" && kind !== "people") return "Kestrel record";
  if (kind === "votes") return title && title.length < 32 ? "Vote " + title : "Roll call";
  if (kind === "people") return title && title.length < 32 ? title : "Legislator profile";
  return title || kind || "Kestrel";
}

/** The links in an answer that can be shown as Sources: Kestrel pages the checks accepted. */
export function sourcesFrom(
  answer: string,
  checks: AssistantChecksView | null,
  origin: string,
  saved?: readonly { href: string; label: string }[],
): { href: string; label: string }[] {
  const bad = flagged(checks?.links.unverified ?? [], origin);
  const seen = new Set<string>();
  const out: { href: string; label: string }[] = [];
  const add = (href: string, label?: string) => {
    if (!isKestrelLink(href, origin)) return;
    if (isFlagged(href, bad, origin)) return;
    const key = normal(href.startsWith("/") ? origin + href : href);
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ href, label: checks?.links.labels?.[key] ?? sourceLabel(href, label) });
  };
  if (saved) {
    const links = sourcesFrom(answer, checks, origin);
    for (const { href, label } of saved) add(href, label.startsWith("/") ? links.find(link => link.href === href)?.label : label);
    return out;
  }
  for (const match of answer.matchAll(MARKDOWN_LINK)) if (match[2]) add(match[2], match[1]);
  for (const match of answer.matchAll(BARE_URL)) add(match[0].replace(/[.,;:]+$/, ""));
  return out;
}

/** The checks line: every flag, one plain sentence each. Never an edit to the answer. */
export function checksLines(checks: AssistantChecksView | null): string[] {
  if (!checks) return [];
  const lines: string[] = [];
  if (checks.links.unverified.length > 0) {
    lines.push(fill(ASK_COPY.checks_links, { count: checks.links.unverified.length }));
  }
  if (checks.numbers.missing.length > 0) {
    lines.push(fill(ASK_COPY.checks_numbers, { count: checks.numbers.missing.length }));
  }
  if (checks.voteWords) lines.push(ASK_COPY.checks_vote_words);
  return lines;
}

/** Both entry points use the same chat address and optional source-page context. */
export function fullViewHref(id: string, context?: { page: string | null; subject: { type: string; id: string; title: string } | null }) {
  const query = new URLSearchParams();
  if (context?.page) {
    query.set("page", context.page);
    if (context.subject) {
      query.set("type", context.subject.type); query.set("subject", context.subject.id); query.set("title", context.subject.title);
    }
  }
  return "/assistant/" + encodeURIComponent(id) + (query.size ? "?" + query.toString() : "");
}
