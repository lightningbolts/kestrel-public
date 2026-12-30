// K-802: models copy dates from tool results as 2025-04-30. A reader expects "Apr 30, 2025",
// as every other page shows them. Dates inside links, code and timestamps are left alone.
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const ISO_DATE = /(^|[^\w/=(.:-])(\d{4})-(\d{2})-(\d{2})(?![\w.\/-]|:\d|T\d)/g;

/** Rewrite bare ISO dates in prose; leaves fenced and inline code untouched. */
export function readableDates(text: string): string {
  return text
    .split(/(```[\s\S]*?```|`[^`\n]*`)/)
    .map((part, i) => i % 2 ? part : part.replace(ISO_DATE, (all, lead: string, y: string, m: string, d: string) => {
      const month = MONTHS[Number(m) - 1];
      const day = Number(d);
      return month && day >= 1 && day <= 31 ? `${lead}${month} ${day}, ${y}` : all;
    }))
    .join("");
}
