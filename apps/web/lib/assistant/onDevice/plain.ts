// K-827: the on-device model copies record field values into its answer: "It is currently in the
// to_executive stage", "The result from search_people shows ...". Readers are lobbyists, not
// programmers. The answer is put in plain words before it is shown: a stage code becomes its label
// from lib/stages, a tool's name becomes Kestrel's records, and any other word joined by
// underscores is split into words. Links and code spans are left as they are.
import { sourceLabel } from "../client/view";
import { isStage, stageLabel } from "@/lib/stages";

const TOOL = /^(?:get|search|find|count|list|compare|recent)_[a-z_]+$/;
const LINK_OR_CODE = /(\[[^\]]*\]\([^)]*\)|`[^`]*`|https?:\/\/\S+)/g;

function plainPart(text: string, tools: readonly string[]): string {
  const isTool = (w: string) => tools.includes(w) || TOOL.test(w);
  return text
    // K-836: "according to the provided record" reads like a chatbot, not a records service.
    .replace(/\b(?:the )?(?:provided|given|supplied) (?:records?|information|data|results?|context)\b/gi, "Kestrel's records")
    // "in the to_executive stage" → "at the “To the governor” stage"
    .replace(/\b(?:in|at) the ([a-z]+(?:_[a-z]+)+) stage\b/g, (m, code: string) =>
      isStage(code) ? `at the “${stageLabel(code)}” stage` : m)
    // "The result from search_people shows" → "Kestrel's records show"
    .replace(/\b(?:the )?(?:results?|output|response|data) (?:from|of) (?:the )?([a-z]+(?:_[a-z]+)+)(?: tool)? shows?\b/gi, (m, name: string) =>
      isTool(name) ? "Kestrel's records show" : m)
    .replace(/\b(?:the )?(?:results?|output|response|data) (?:from|of) (?:the )?([a-z]+(?:_[a-z]+)+)(?: tool)?/gi, (m, name: string) =>
      isTool(name) ? "Kestrel's records" : m)
    .replace(/\b(?:the )?([a-z]+(?:_[a-z]+)+) tool\b/gi, (m, name: string) => (isTool(name) ? "Kestrel's records" : m))
    .replace(/\b[a-z]+(?:_[a-z]+)+\b/gi, (word: string) => {
      const lower = word.toLowerCase();
      if (isStage(lower)) {
        // "passed_both chambers" reads "passed both chambers"; a code that is not the start of its
        // label ("to_executive") reads as the label ("to the governor").
        const words = lower.replace(/_/g, " ");
        const label = stageLabel(lower).toLowerCase();
        return label.startsWith(words) ? words : label;
      }
      if (isTool(lower)) return "Kestrel's records";
      return word.replace(/_/g, " ");
    });
}

const UUID = /[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}/gi;

function withoutIds(text: string): string {
  if (!text.match(UUID)) return text;
  return text.replace(UUID, "\u0000")
    .replace(/(?:,? *(?:and |with |whose )?(?:her |his |their |its |the )?(?:(?:person|committee|bill|vote|list)[_ ]*)?(?:uu)?id\b *(?:is|:|=)? *)?[`*]*\u0000[`*]*/gi, "\u0000")
    .replace(/ *\( *\u0000 *\)/g, "")
    .replace(/(^|[.!?]) *\u0000\./g, "$1")
    .replace(/ *,? *\u0000,?/g, "");
}

/** Clean visible text and link labels while keeping the checked destination intact. */
export function plainAnswer(text: string, tools: readonly string[] = []): string {
  // K-840: "The results from `get_hearings`" showed the tool's name, because code spans are left
  // as written. A code span holding only a tool's name, or (K-852) a stage code, is
  // unwrapped first; other code stays.
  const unwrapped = text.replace(/`([a-z]+(?:_[a-z]+)+)`/gi, (span, word: string) =>
    tools.includes(word) || TOOL.test(word) || isStage(word.toLowerCase()) ? word : span);
  const clean = unwrapped.replace(/\[([^\]]*)\]\(([^)]+)\)|https?:\/\/[^\s)]+|[^[]+?(?=\[|https?:\/\/|$)/g,
    (part, label?: string, href?: string) => {
      if (href) {
        // K-1180: a link whose words are only a record's code ("[to_executive](...)") is put in words too.
        const words = /^\s*[a-z]+(?:_[a-z]+)+\s*$/.test(label!) ? plainPart(label!.trim(), tools) : label!;
        return "[" + (withoutIds(words).trim() || sourceLabel(href)) + "](" + href + ")";
      }
      if (/^https?:/.test(part) && part.match(UUID)) {
        const url = part.replace(/[.,;:]+$/, "");
        return "[" + sourceLabel(url) + "](" + url + ")" + part.slice(url.length);
      }
      return withoutIds(part);
    }).trim();
  return clean.split(LINK_OR_CODE).map((part, i) => (i % 2 === 1 ? part : plainPart(part, tools))).join("");
}

const BARE_NUMBER = /^\s*\**\s*([\d,]+)\s*\**\.?\s*$/;

/** K-836: the number in an answer that is only a number ("264"), or null. */
export function bareNumber(text: string): string | null {
  return BARE_NUMBER.exec(text)?.[1] ?? null;
}
