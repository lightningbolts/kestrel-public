// robots.txt. The public site is open to crawlers, the bot page included, so a site owner who
// finds our User-Agent in their logs can read how our own crawler behaves (app/(public)/bot).
// Workspace, account, and API paths stay out.
import type { MetadataRoute } from "next";
import { CRAWL_DELAY_S, PACED_IN_ROBOTS } from "@/lib/crawlers";
import { ROBOTS_DISALLOW, siteUrl } from "@/lib/site";

export const dynamic = "force-dynamic";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      { userAgent: "*", allow: "/", disallow: [...ROBOTS_DISALLOW] },
      // The pace lib/crawlers.ts holds them to. A crawler reads only the group that names it.
      { userAgent: [...PACED_IN_ROBOTS], allow: "/", disallow: [...ROBOTS_DISALLOW], crawlDelay: CRAWL_DELAY_S },
    ],
    sitemap: `${siteUrl()}/sitemap.xml`,
  };
}
