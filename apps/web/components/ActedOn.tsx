// The legislature's own date for a feed row filed under another day's heading (lib/feedDays.ts,
// decision 0510): an action dated April 30, 2025 that Kestrel first read today sits under today,
// with its own date in the row, so the heading never claims a date the action does not have.
import { actedOn } from "@/lib/feedDays";
import { formatDate } from "@/lib/format";

export function ActedOn({ occurredOn, day }: { occurredOn: string | null | undefined; day: string }) {
  const d = actedOn(occurredOn, day);
  return d ? (
    <div className="note">
      <time dateTime={d}>{formatDate(d)}</time>
    </div>
  ) : null;
}
