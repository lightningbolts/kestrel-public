// /sitemap.xml: the index of the sitemap's files (K-1141, decision 0954). The files' names come from
// a list kept for a day, not from a query for each request.
import { sitemapFiles } from "@/lib/data/sitemap";
import * as route from "@/lib/route";
import { siteUrl } from "@/lib/site";
import { indexXml, xmlResponse } from "@/lib/sitemapXml";

export const dynamic = "force-dynamic";

export const GET = route.public(async function GET() {
  // The section pages need no database, so the index always has them.
  const files = await sitemapFiles().catch((error: unknown) => {
    console.warn("sitemap: no list of files", error);
    return [];
  });
  return xmlResponse(indexXml(siteUrl(), ["pages.xml", ...files]));
});
