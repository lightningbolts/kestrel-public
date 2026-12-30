/** "auto" until the reader chooses: the web on a wide screen, the table on a phone (dashboards.css). */
export type ViewMode = "auto" | "web" | "tree" | "table";

export function parseView(value: string | null | undefined): ViewMode {
  return value === "web" || value === "tree" || value === "table" ? value : "auto";
}
