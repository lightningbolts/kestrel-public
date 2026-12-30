// The map tiles' base URL (TILES_URL): our R2 custom domain in production, a local static server
// in development. Empty means no map: the dashboards show their tables alone.
export function tilesUrl(): string | null {
  const v = (process.env.TILES_URL ?? "").trim().replace(/\/+$/, "");
  return /^https?:\/\//.test(v) ? v : null;
}
