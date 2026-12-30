// Beside an organization's total for a period, when one report is more than half of it (K-978,
// decision 0875): "$10,000,286 of this is one report, September 2026", with a link to the report. The
// report stands as filed; a reader can see what makes the total large.
import { OutLink } from "@/components/OutLink";
import { filingLabel, money, notesOneReport } from "@/lib/data/lobbyingLabels";
import type { OneReport as Report } from "@/lib/data/lobbyingOneReport";

export function OneReport({ place, report }: { place: string; report: Report | undefined }) {
  // Maryland's total is one published figure, never the sum of several reports (K-1005).
  if (!report || !notesOneReport(place)) return null;
  const words = `one report, ${filingLabel(place, report.start, report.end)}`;
  return (
    <span className="note block">
      {money(report.amount)} of this is{" "}
      <OutLink href={report.url} fallback={words}>
        {words}
      </OutLink>
    </span>
  );
}
