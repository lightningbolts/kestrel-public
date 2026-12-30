// GET /rules/filings/[id]/ics?kind=comments | hearing&n=1 (K-941, decision 0842): a rule filing's
// comment deadline or hearing as an RFC 5545 calendar file. Public with the middleware's per-IP
// rate limit; junk or missing ids answer 404.
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { loadRuleFiling } from "@/lib/data/rules";
import { buildRuleIcs } from "@/lib/data/rulesIcs";
import { formatRuleTime, isUuid, naturalAgencyName, rulesDayKey } from "@/lib/data/rulesKinds";
import { formatDate } from "@/lib/format";
import { siteUrl } from "@/lib/site";
import { safeExternalUrl } from "@/lib/url";

export const dynamic = "force-dynamic";

const NOT_FOUND = { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" };
const UNAVAILABLE = { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" };

function missing(what: string): Response {
  return new Response(`${what} not found.`, { status: 404, headers: NOT_FOUND });
}

export const GET = route.public(async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!isUuid(id)) return missing("Rule filing");
  try {
    const data = await sharedRead(["rules-filing", id, rulesDayKey(null)], (client) => loadRuleFiling(client, id));
    if (!data) return missing("Rule filing");
    const { filing, hearings, comment } = data;
    const url = new URL(request.url);
    const asked = (url.searchParams.get("kind") ?? "").toLowerCase();
    const operativeClose = comment.operative ? comment.closeOn : null;
    const kind = asked || (operativeClose ? "comments" : "hearing");
    const pageUrl = `${siteUrl()}/rules/filings/${filing.id}`;
    const notice = safeExternalUrl(filing.sourceUrl);
    const agency = filing.agencyName ? `${naturalAgencyName(filing.agencyName)}, ` : "";
    if (kind === "comments" || kind === "deadline") {
      if (!operativeClose) return missing("Comment deadline");
      const body = buildRuleIcs({
        uid: `rule-comments-${filing.id}`,
        title: `Comments close: ${filing.title ?? filing.documentNumber}`,
        day: operativeClose,
        timeZone: filing.timezone,
        description: [
          `${agency}${filing.documentNumber}, ${filing.kind}.`,
          `Comments close ${formatDate(operativeClose)}.`,
          notice ? `Agency notice: ${notice}` : null,
          `Filing on Kestrel: ${pageUrl}`,
        ]
          .filter(Boolean)
          .join("\n"),
        url: notice ?? pageUrl,
      });
      return new Response(body, {
        status: 200,
        headers: {
          "content-type": "text/calendar; charset=utf-8",
          "content-disposition": `attachment; filename="rule-comments-${filing.id}.ics"`,
          "cache-control": "public, max-age=300, s-maxage=600, stale-while-revalidate=3600",
        },
      });
    }
    if (kind === "hearing") {
      const n = Number(url.searchParams.get("n") ?? "1");
      const hearing = Number.isInteger(n) ? hearings.find((h) => h.ordinal === n) : undefined;
      if (!hearing) return missing("Hearing");
      const body = buildRuleIcs({
        uid: `rule-hearing-${filing.id}-${hearing.ordinal}`,
        title: `Rule hearing: ${filing.title ?? filing.documentNumber}`,
        day: hearing.heldOn,
        time24: hearing.time24,
        timeZone: filing.timezone,
        location: hearing.place,
        description: [
          `${agency}${filing.documentNumber}, ${filing.kind}.`,
          `Hearing ${formatDate(hearing.heldOn)}${hearing.time24 ? ` at ${formatRuleTime(hearing.time24)}` : ""}.`,
          hearing.place ? `Place: ${hearing.place}` : null,
          hearing.link ? `Meeting link: ${hearing.link}` : null,
          notice ? `Agency notice: ${notice}` : null,
          `Filing on Kestrel: ${pageUrl}`,
        ]
          .filter(Boolean)
          .join("\n"),
        url: notice ?? pageUrl,
      });
      return new Response(body, {
        status: 200,
        headers: {
          "content-type": "text/calendar; charset=utf-8",
          "content-disposition": `attachment; filename="rule-hearing-${filing.id}-${hearing.ordinal}.ics"`,
          "cache-control": "public, max-age=300, s-maxage=600, stale-while-revalidate=3600",
        },
      });
    }
    return missing("Calendar event");
  } catch (error) {
    console.error("rule filing ics failed", error);
    return new Response("Rule calendar is not available right now.", { status: 503, headers: UNAVAILABLE });
  }
});
