// Display helpers shared by the public and workspace topic comparison pages (K-951).
import { legislatureName } from "@/lib/congress";
import { displayHeading } from "@/lib/data/statutes";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { ALL_YEARS, COPY, HOUSE, SENATE } from "@/lib/topics/copy";
import type { TopicAddress } from "@/lib/topics/address";
export { joinNames } from "@/lib/topics/names";

export function placeLabel(abbr: string, loaded?: { abbr: string; name: string; kind: string }): string {
  if (loaded) return legislatureName(loaded);
  return TOPIC_PLACES[abbr] ?? abbr.toUpperCase();
}

export function headingName(heading: string | null): string {
  return displayHeading(heading) ?? "";
}

export function filterWords(addr: TopicAddress): string {
  const years = addr.years ?? ALL_YEARS;
  const chamber = addr.chamber === "lower" ? HOUSE : addr.chamber === "upper" ? SENATE : null;
  const statusKey = addr.group ?? addr.status;
  const status =
    statusKey === "enacted"
      ? COPY.group_enacted
      : statusKey === "open"
        ? COPY.group_open
        : statusKey === "ended"
          ? COPY.group_ended
          : null;
  // Only a filter that narrows the list is named: "All" on its own says nothing.
  return [years, chamber, status].filter(Boolean).join(" · ");
}
