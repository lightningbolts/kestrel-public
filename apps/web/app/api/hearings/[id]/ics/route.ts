// GET /api/hearings/[id]/ics (K-915; T14 item 4): one public hearing as an RFC 5545 calendar file.
// Public with the middleware's per-IP rate limit (AGENTS.md rule 17), reading only core public
// tables through withPublic. Unknown or malformed ids answer 404, never a 500.
import * as route from "@/lib/route";
import { fillLink, hearingTimeKnown, takesTestimony, withPublic } from "@/lib/data/public";
import { buildHearingIcs } from "@/lib/ics";
import { siteUrl } from "@/lib/site";
import { safeExternalUrl } from "@/lib/url";

export const dynamic = "force-dynamic";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type HearingItem = {
  identifier: string | null;
  title: string | null;
  kind: string | null;
  description: string | null;
};

type IcsRow = {
  id: string;
  sourceKey: string;
  kind: string;
  startsAt: Date | string;
  endsAt: Date | string | null;
  location: string | null;
  status: string;
  agendaUrl: string | null;
  chamberName: string | null;
  committeeName: string | null;
  jurisdictionName: string;
  timeZone: string;
  abbr: string;
  testimonyPattern: string | null;
  items: HearingItem[] | null;
  /** The persisted revision: core.hearings.last_run_id, monotonic for each hearing row. */
  revision: number | string | null;
};

const NOT_FOUND = {
  "content-type": "text/plain; charset=utf-8",
  "cache-control": "no-store",
};
const UNAVAILABLE = {
  "content-type": "text/plain; charset=utf-8",
  "cache-control": "no-store",
};
const ICS_HEADERS = { "content-type": "text/calendar; charset=utf-8" };

function notFound(): Response {
  return new Response("Hearing not found.", { status: 404, headers: NOT_FOUND });
}

async function hearingForIcs(id: string): Promise<IcsRow | null> {
  return withPublic(async (client) => {
    const { rows } = await client.query<IcsRow>(
      `select h.id, h.source_key as "sourceKey", h.kind,
              h.starts_at as "startsAt", h.ends_at as "endsAt", h.location, h.status,
              h.agenda_url as "agendaUrl",
              ch.name as "chamberName", cm.name as "committeeName",
              j.name as "jurisdictionName", j.timezone as "timeZone", j.abbr,
              cl.url_pattern as "testimonyPattern",
              coalesce(h.last_run_id, 0) as revision,
              coalesce((select json_agg(json_build_object(
                          'identifier', b.identifier,
                          'title', coalesce(b.short_title, b.title),
                          'kind', hi.item_kind,
                          'description', hi.description) order by hi.ordinal)
                          from core.hearing_items hi
                          left join core.bills b on b.id = hi.bill_id
                         where hi.hearing_id = h.id), '[]') as items
         from core.hearings h
         join core.jurisdictions j on j.id = h.jurisdiction_id
         left join core.committees cm on cm.id = h.committee_id
         left join core.chambers ch on ch.id = h.chamber_id
         left join core.civic_links cl
                on cl.jurisdiction_id = h.jurisdiction_id and cl.kind = 'testimony_signup'
        where h.id = $1 and h.removed_at is null`,
      [id],
    );
    return rows[0] ?? null;
  });
}

/** The event's title: its committee, or the floor session when it has no committee. */
function hearingTitle(row: IcsRow): string {
  if (row.committeeName) return row.committeeName;
  if (row.kind === "floor") return "Floor session";
  if (row.chamberName) return `${row.chamberName} session`;
  return "Hearing";
}

function descriptionOf(row: IcsRow, title: string, agendaUrl: string | null, testimonyUrl: string | null): string {
  const items = Array.isArray(row.items) ? row.items : [];
  const lines = [
    [row.jurisdictionName, row.chamberName, title].filter(Boolean).join(", "),
  ];
  if (items.length > 0) {
    lines.push("Agenda:");
    for (const item of items) {
      const label = item.identifier ?? item.title ?? item.description;
      if (!label) continue;
      const extra = item.identifier && item.title ? `: ${item.title}` : item.identifier ? "" : item.description && item.description !== label ? `: ${item.description}` : "";
      lines.push(`- ${label}${extra}`);
    }
  }
  if (agendaUrl) lines.push(`Agenda: ${agendaUrl}`);
  if (testimonyUrl) lines.push(`Sign up to testify: ${testimonyUrl}`);
  return lines.join("\n");
}

export const GET = route.public(async function GET(
  _request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!UUID.test(id)) return notFound();
  try {
    const row = await hearingForIcs(id);
    if (!row) return notFound();
    const items = Array.isArray(row.items) ? row.items : [];
    const testimonyUrl =
      row.testimonyPattern &&
      takesTestimony({
        status: row.status,
        kind: row.kind,
        items: items.map((i) => ({
          billId: null,
          identifier: i.identifier,
          path: null,
          title: i.title,
          kind: i.kind ?? "other",
          description: i.description,
          baseNumber: null,
          session: null,
        })),
      })
        ? fillLink(row.testimonyPattern, { hearing: row.sourceKey })
        : null;
    const agendaUrl = safeExternalUrl(row.agendaUrl);
    const title = hearingTitle(row);
    const url = testimonyUrl ?? agendaUrl ?? `${siteUrl()}/hearings#hearing-${row.id}`;
    const revision = Number(row.revision ?? 0);
    const body = buildHearingIcs({
      id: row.id,
      title,
      startsAt: row.startsAt,
      endsAt: row.endsAt,
      timeZone: row.timeZone,
      dateOnly: !hearingTimeKnown(row.startsAt, row.timeZone),
      location: row.location,
      status: row.status,
      sequence: Number.isFinite(revision) ? revision : 0,
      url,
      description: descriptionOf(row, title, agendaUrl, testimonyUrl),
    });
    return new Response(body, {
      status: 200,
      headers: {
        ...ICS_HEADERS,
        "content-disposition": `attachment; filename="hearing-${row.id}.ics"`,
        "cache-control": "public, max-age=300, s-maxage=600, stale-while-revalidate=3600",
      },
    });
  } catch (error) {
    console.error("hearing ics failed", error);
    return new Response("Hearing calendar is not available right now.", { status: 503, headers: UNAVAILABLE });
  }
});
