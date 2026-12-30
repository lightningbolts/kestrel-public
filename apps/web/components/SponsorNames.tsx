import { SPONSORS_NAMED } from "@/lib/eventText";

/** The names a grouped sponsor row does not have room for, one click away in place (K-1063). */
export function SponsorNames({ names }: { names: readonly string[] | undefined }) {
  if (!names || names.length <= SPONSORS_NAMED) return null;
  return (
    <details className="sponsor-names">
      <summary>All {names.length} names</summary>
      <p className="note">{names.join(", ")}</p>
    </details>
  );
}
