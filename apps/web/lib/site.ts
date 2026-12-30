// The site's own address and the public pages crawlers may read (lib/data/sitemap.ts and robots.ts).

/** The app's address, from APP_URL, without a trailing slash. */
export function siteUrl(): string {
  return (process.env.APP_URL ?? "http://localhost:3000").replace(/\/+$/, "");
}

/** The public sections a search engine should know about (design spec section 9 navigation). */
export const SITEMAP_PATHS = [
  "/",
  "/reps",
  "/people",
  "/bills",
  "/hearings",
  "/votes",
  "/executive-orders",
  "/law",
  "/law/wa",
  "/law/us",
  "/statutes",
  "/rules",
  "/rules/wa",
  "/dashboards",
  "/dashboards/wa",
  "/dashboards/us",
  "/dashboards/topics",
  "/connections",
  "/lobbying",
  "/civic",
  "/for-organizations",
  "/bot",
  "/privacy",
  "/terms",
] as const;

/**
 * Paths that are for signed-in members, one person, or machines. Crawlers stay out of them; the
 * session check (lib/route.ts) would turn them away anyway.
 */
export const ROBOTS_DISALLOW = ["/w", "/api/", "/auth/", "/invite/", "/unsubscribe/", "/sign-in", "/sign-up", "/find"] as const;
