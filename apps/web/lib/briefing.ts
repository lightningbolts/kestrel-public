// "Copy briefing" (K-940, decision 0841): the selected bills of a list as a short briefing a lobbyist
// pastes into an email or a client note. Pure. One line per bill, in the order the table shows:
// number, title, status, next hearing, position, link. Plain text and rich text say the same.
export type BriefingRow = {
  identifier: string;
  title: string;
  /** The stage as the table says it, such as "Passed the House". */
  status: string;
  /** The next hearing on the bill's agenda, as the reader's page would print it; null when none is set. */
  nextHearing: string | null;
  /** The holder's position, such as "Support"; null when none is set. */
  position: string | null;
  /** The bill's public page. */
  url: string;
};

const NONE = { hearing: "none scheduled", position: "none set" };

function escapeHtml(value: string): string {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** The heading line: how many bills, from where, and when it was read. */
export function briefingHeading(count: number, list: string, asOf: string): string {
  return `${count === 1 ? "1 bill" : `${count.toLocaleString("en-US")} bills`} from ${list}, as of ${asOf}. Source: Kestrel.`;
}

export function formatBriefing(rows: readonly BriefingRow[], heading: string): { text: string; html: string } {
  const text = [
    heading,
    ...rows.map(
      (r) =>
        `${r.identifier}, ${r.title}. Status: ${r.status}. Next hearing: ${r.nextHearing ?? NONE.hearing}. Position: ${r.position ?? NONE.position}. ${r.url}`,
    ),
  ].join("\n");
  const html =
    `<p>${escapeHtml(heading)}</p><ul>` +
    rows
      .map(
        (r) =>
          `<li><a href="${escapeHtml(r.url)}"><strong>${escapeHtml(r.identifier)}</strong></a>, ${escapeHtml(r.title)}. ` +
          `Status: ${escapeHtml(r.status)}. Next hearing: ${escapeHtml(r.nextHearing ?? NONE.hearing)}. ` +
          `Position: ${escapeHtml(r.position ?? NONE.position)}.</li>`,
      )
      .join("") +
    "</ul>";
  return { text, html };
}
