// The mounts the dashboards and maps pass to the Ask AI panel (K-728). Each helper writes the
// subject id exactly as the routes and facts builders read it, so a page, the map's side panel,
// and a test cannot drift apart. No server code and no reads: the page already has every value.
import type { BillTypeGroup } from "@/lib/map/billTypes";
import type { SubjectMount, SubjectPart } from "./panel";

/** The dashboards index: the one stored national row. */
export function nationalMount(asOf: string | null): SubjectMount {
  return { kind: "dashboard", id: "national", asOf };
}

/** One legislature's dashboard, for the bill-type group on show, with its panels as parts. */
export function dashboardMount(
  scope: string,
  type: BillTypeGroup,
  asOf: string | null,
  parts?: SubjectPart[],
): SubjectMount {
  return { kind: "dashboard", id: type === "all" ? scope : `${scope}.${type}`, asOf, ...(parts ? { parts } : {}) };
}

/**
 * The slider's chosen weeks for one legislature (K-728): the builder reads whole stored weeks by
 * their Mondays, so `from` and `to` are the Mondays of the span's first and last weeks.
 */
export function trendMount(
  scope: string,
  type: BillTypeGroup,
  fromMonday: string,
  toMonday: string,
  asOf: string | null,
): SubjectMount {
  const base = type === "all" ? scope : `${scope}.${type}`;
  return { kind: "trend", id: `${base}@${fromMonday}..${toMonday}`, asOf };
}

/** One whole district map (the page's panel), or one district on it when `districtId` is given. */
export function districtMapMount(mapKey: string, asOf: string | null, districtId?: string): SubjectMount {
  return { kind: "district_map", id: districtId ? `${mapKey}/${districtId}` : mapKey, asOf };
}
