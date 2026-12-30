// /sitemaps/<file>: one file of the sitemap (K-1141, decision 0954), from a list kept for a day.
import { sitemapFile } from "@/lib/data/sitemap";
import * as route from "@/lib/route";
import { siteUrl } from "@/lib/site";
import { urlsetXml, xmlResponse, xmlUnavailable } from "@/lib/sitemapXml";

export const dynamic = "force-dynamic";

export const GET = route.public(async function GET(_request: Request, { params }: { params: Promise<{ file: string }> }) {
  try {
    const entries = await sitemapFile((await params).file);
    return entries ? xmlResponse(urlsetXml(siteUrl(), entries)) : new Response("Not found", { status: 404 });
  } catch (error) {
    console.warn("sitemap: a file could not be read", error);
    return xmlUnavailable();
  }
});
