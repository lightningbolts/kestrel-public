// "Not current" for the sources a line cites that are past their freshness target (technical spec
// section 7, UI test F-26 and N-09, decision 0114): each by name with its own last read, in the
// legislature's zone. The one phrase the dashboards table, the map panel, and the state page use:
// "Not current: govinfo, last read Nov 25, 2026, 9:05 AM EST; Open States, no successful read on
// record." Wording from Gemini Neon.
import { formatAsOf } from "@/lib/format";
import { sourceName, type BehindSource } from "@/lib/sources";

export function NotCurrent({ behind, timeZone }: { behind: readonly BehindSource[]; timeZone?: string }) {
  if (behind.length === 0) return null;
  return (
    <>
      Not current:{" "}
      {behind.map((b, i) => (
        <span key={b.adapter}>
          {i > 0 ? "; " : ""}
          {sourceName(b.adapter)},{" "}
          {b.lastSuccess ? (
            <>
              last read <time dateTime={String(b.lastSuccess)} suppressHydrationWarning>{formatAsOf(b.lastSuccess, timeZone)}</time>
            </>
          ) : (
            "no successful read on record"
          )}
        </span>
      ))}
      .
    </>
  );
}
