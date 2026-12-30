// What the drawer shows after one on-device turn (K-766): one plain line and at most one action for
// each stop reason, the Kestrel pages the turn's tool results carried, and the fact that a 401 or a
// 429 blocks the composer exactly as a BYOK stop does.
//
// Only types come from `lib/assistant/onDevice`: this module is imported statically by the lazy
// drawer chunk, and the loop itself stays behind `await import()` in Drawer.send.
import type { OnDeviceResult, OnDeviceStop } from "@/lib/assistant/onDevice";
import { ON_DEVICE_COPY } from "./copy";
import { sourceLabel, sourcesFrom } from "./view";

/**
 * The name a running on-device turn shows before its result returns. The type pins it to the
 * loop's own model name, so a change there fails typecheck here rather than drifting quietly.
 */
export const ON_DEVICE_MODEL_NAME: OnDeviceResult["model"] = "chrome-built-in";

/** The one action a non-done on-device outcome offers. */
export type OnDeviceAction = "settings" | "try_again" | "download";

/** The result's status or stop reason, as the drawer names it. */
export type OnDeviceOutcomeKind = OnDeviceStop | "done" | "failed" | "aborted";

export type OnDeviceOutcome = {
  kind: OnDeviceOutcomeKind;
  /** The one plain line inside the turn; null when the answer speaks or a drawer state does. */
  line: string | null;
  /** The one action beside the line, when there is one. */
  action: OnDeviceAction | null;
  /** The existing per-turn state this outcome reuses (a tool cap belongs to its turn). */
  error: "tool_cap" | null;
  /** The drawer-wide state this outcome moves to, which blocks the composer. */
  state: "signed_out" | "daily_limit" | null;
};

function outcome(
  kind: OnDeviceOutcomeKind,
  parts: Partial<Omit<OnDeviceOutcome, "kind">> = {},
): OnDeviceOutcome {
  return { kind, line: null, action: null, error: null, state: null, ...parts };
}

/**
 * One result, one line. A done turn keeps the existing answer path. A context stop reuses the loop's
 * own TOO_LARGE words. A cap or a budget belongs to its turn like a tool cap; a rate or free refusal
 * is today's daily limit and shuts the composer; a signed-out turn is the signed-out state.
 */
export function onDeviceOutcome(result: OnDeviceResult): OnDeviceOutcome {
  if (result.status === "done") return outcome("done");
  if (result.status === "aborted") return outcome("aborted");
  if (result.status === "failed") {
    return outcome("failed", { line: ON_DEVICE_COPY.failed, action: "settings" });
  }
  switch (result.stopped) {
    case "context":
      return outcome("context", { line: ON_DEVICE_COPY.too_large, action: "settings" });
    case "steps":
      return outcome("steps", { line: ON_DEVICE_COPY.steps, action: "try_again" });
    case "invalid":
      return outcome("invalid", { line: ON_DEVICE_COPY.invalid, action: "try_again" });
    case "rate":
    case "free":
      return outcome(result.stopped, { state: "daily_limit" });
    case "cap":
    case "budget":
      return outcome(result.stopped, { error: "tool_cap" });
    case "signed_out":
      return outcome("signed_out", { state: "signed_out" });
    case "downloadable":
      return outcome("downloadable", { line: ON_DEVICE_COPY.downloadable, action: "download" });
    case "downloading":
      return outcome("downloading", { line: ON_DEVICE_COPY.still_downloading, action: "try_again" });
    default:
      // A status the loop grew after this task: say the model could not answer, not nothing.
      return outcome("failed", { line: ON_DEVICE_COPY.failed, action: "settings" });
  }
}

function normal(url: string): string {
  return url.replace(/\/+$/, "");
}

/** A Kestrel page: a same-site path, or the site's own origin, never `//host` and never a scheme. */
function isKestrelLink(href: string, origin: string): boolean {
  if (href.startsWith("/") && !href.startsWith("//")) return true;
  return origin.length > 0 && href.startsWith(`${origin}/`);
}

/**
 * Merge checked citations with the loop's selected records, keeping the subject first.
 */
export function onDeviceSources(
  answer: string,
  checks: OnDeviceResult["checks"] | null,
  urls: readonly string[],
  origin: string,
): { href: string; label: string }[] {
  const out = sourcesFrom(answer, checks ?? null, origin);
  const bad = new Set(
    (checks?.links.unverified ?? []).map((url) => normal(url.startsWith("/") ? `${origin}${url}` : url)),
  );
  const key = (href: string) => normal(href.startsWith("/") ? `${origin}${href}` : href);
  const seen = new Set(out.map((source) => key(source.href)));
  for (const href of urls) {
    if (!isKestrelLink(href, origin)) continue;
    if (bad.has(key(href))) continue;
    if (seen.has(key(href))) continue;
    seen.add(key(href));
    out.push({ href, label: checks?.links.labels?.[key(href)] ?? sourceLabel(href) });
  }
  if (checks?.subject && urls[0]) {
    const first = out.findIndex(source => key(source.href) === key(urls[0]!));
    if (first > 0) out.unshift(...out.splice(first, 1));
  }
  return out;
}
