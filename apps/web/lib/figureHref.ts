// The address of the list behind a dashboard number. Ids are derived from each figure's key, so a
// link stays the same across refreshes. Apart from lib/data/dashboards so the map, a client
// component, can link a number without loading the database code. A figure the map's time slider
// adds up in the browser carries its list's address as its id (lib/map/range.ts, K-475).
export function figureHref(id: string): string {
  if (typeof id === "string" && id.startsWith("/")) return id;
  return `/dashboards/figures/${id}`;
}
