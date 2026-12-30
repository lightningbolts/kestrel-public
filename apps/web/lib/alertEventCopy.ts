// Wording for K-997, from ~/kestrel-runs/briefs/K-997-copy.json verbatim.

export const COPY = {
  saveButton: "Save in this browser",
  alertHeading: "From your alert",
  alertNote: "This bill is not on any workspace list, so later changes will not appear here as new.",
  reviewPosition: "Review position set on an older version",
  nextHearing: "Next hearing: {date}",
} as const;

/** Fill a copy template's {name} placeholders without treating the value as a pattern. */
export function fill(template: string, values: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (whole, key: string) =>
    Object.hasOwn(values, key) ? values[key]! : whole,
  );
}
