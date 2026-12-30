// The vote page's district shapes (K-226, decision 0305): each cast placed on the district (or,
// on the U.S. Senate, the state) its member held on the vote date, for the MapLibre map above the
// tile grid. core.vote_casts.district_at_vote and party_at_vote are often empty (a U.S. House
// roll call can have every cast linked to a person and none with a district), so the district and
// party come from the member's role in the vote's chamber on the day, and the cast's own columns
// are only the fallback for a cast with no such role. A cast with neither takes the party letter
// Congress prints after the name ("Graham (R-SC)").
//
// One query, bound to indexes all the way (AGENTS.md rule 25): the casts by vote_casts_vote, each
// member's role through the person_roles exclusion index (person, chamber, date range), and each
// district by districts_chamber_id_plan_year_code_key. EXPLAIN ANALYZE on a 384-cast New
// Hampshire House roll call: 15 ms, no sequential scan.
import type { ClientBase } from "pg";
import type { EmptyDistrict } from "@/lib/map/voteShading";
import { shortName, shortTitle } from "@/lib/seats";

/** Which tile file draws the chamber's shapes (services/ingest maptiles DISTRICT_LAYERS). */
export type VoteMapSource = "states" | "congress" | "upper" | "lower";

export type VoteMapSeat = {
  personId: string | null;
  /** "A. Moreno" */
  name: string;
  /** "Rep." */
  title: string;
  party: string | null;
  position: string;
  /** The district code ("15", "Hillsborough 3"), or a senator's state ("WA"). */
  district: string | null;
  /** The map feature the seat shades: a core.districts id, or a state's lower-case postal code. */
  unit: string | null;
  /** The feature's name for the hover note ("District 15", "Washington"). */
  unitName: string | null;
};

export type VoteMapData = {
  chamberId: string;
  source: VoteMapSource;
  /** The chamber's extent (west, south, east, north), or null for the national view. */
  bbox: number[] | null;
  /**
   * Whether the district plan of the vote date is the one in effect today. The tiles hold only
   * today's plan (decision 0082), so an older plan's districts have no shapes to shade.
   */
  current: boolean;
  seats: VoteMapSeat[];
  /**
   * The districts of the vote's plan that no cast is placed on (none on the U.S. Senate, or for an
   * earlier plan): vacant on the vote date, a delegate's seat, or a member with no cast on record.
   */
  empty: EmptyDistrict[];
};

/** The tile file for a chamber: states for the U.S. Senate, congress for the U.S. House. */
export function mapSource(chamberId: string, kind: string): VoteMapSource {
  if (chamberId === "us-upper") return "states";
  if (chamberId === "us-lower") return "congress";
  return kind === "lower" ? "lower" : "upper";
}

type Row = {
  personId: string | null;
  given: string | null;
  family: string | null;
  printed: string;
  party: string | null;
  position: string;
  district: string | null;
  state: string | null;
  districtId: string | null;
  districtName: string | null;
};

type Head = {
  chamberId: string;
  kind: string;
  memberTitle: string | null;
  bbox: number[] | null;
  current: boolean | null;
  votedOn: string;
  planYear: number | null;
};

/** The vote's casts placed on the map, or null for no such roll call. */
export async function voteMapData(client: ClientBase, voteId: string): Promise<VoteMapData | null> {
  const head = await client.query<Head>(
    `select v.chamber_id as "chamberId", ch.kind, ch.member_title as "memberTitle",
            (select m.bbox from ml.district_maps m where m.map_key = v.chamber_id) as bbox,
            p.current, p.plan_year as "planYear", v.voted_on::text as "votedOn"
       from core.votes v join core.chambers ch on ch.id = v.chamber_id
       left join lateral (
         select d.plan_year,
                d.valid_from <= current_date and (d.valid_to is null or d.valid_to > current_date) as current
           from core.districts d
          where d.chamber_id = v.chamber_id and d.kind = 'base'
          order by (d.valid_from <= v.voted_on and (d.valid_to is null or d.valid_to > v.voted_on)) desc,
                   abs(d.valid_from - v.voted_on)
          limit 1) p on true
      where v.id = $1 and v.record_kind = 'roll_call'`,
    [voteId],
  );
  const h = head.rows[0];
  if (!h) return null;
  const { rows } = await client.query<Row>(
    `with v as (select id, chamber_id, voted_on from core.votes where id = $1),
     plan as (
       select d.plan_year from core.districts d join v on d.chamber_id = v.chamber_id
        where d.kind = 'base'
        order by (d.valid_from <= v.voted_on and (d.valid_to is null or d.valid_to > v.voted_on)) desc,
                 abs(d.valid_from - v.voted_on)
        limit 1)
     select c.person_id as "personId", p.given_name as given, p.family_name as family,
            coalesce(p.full_name, c.name_raw) as printed,
            coalesce(r.party, c.party_at_vote,
                     substring(c.name_raw from '[(]([A-Z])-[A-Z]{2}(?:-[0-9]+)?[)]$')) as party, c.position,
            coalesce(rd.code, c.district_at_vote) as district,
            case when v.chamber_id = 'us-upper' then coalesce(
              nullif(split_part(r.seat_label, ',', 1), ''),
              substring(c.name_raw from '-([A-Z]{2})[)]$')) end as state,
            d.id::text as "districtId", d.name as "districtName"
       from v join core.vote_casts c on c.vote_id = v.id
       left join core.people p on p.id = c.person_id
       left join lateral (
         select r.party, r.district_id, r.seat_label from core.person_roles r
          where r.person_id = c.person_id and r.chamber_id = v.chamber_id
            and daterange(r.start_date, r.end_date, '[)') @> v.voted_on
          order by r.start_date desc
          limit 1) r on true
       left join core.districts rd on rd.id = r.district_id
       left join core.districts d on d.chamber_id = v.chamber_id and d.plan_year = (select plan_year from plan)
                                 and d.code = coalesce(rd.code, c.district_at_vote)
                                 and d.kind = 'base'
      order by coalesce(p.sort_name, c.name_raw)`,
    [voteId],
  );
  const title = shortTitle(h.memberTitle);
  const senate = h.chamberId === "us-upper";
  // The plan's districts with no cast on them (decision 0311), and why: a district no role covers
  // on the vote date was vacant, and one held only by a non-voting seat is a delegate's (decision
  // 0263). The districts come by districts_chamber_id_plan_year_code_key, and only the few with no
  // cast look up their roles, by person_roles_district.
  let empty: EmptyDistrict[] = [];
  if (!senate && h.current && h.planYear !== null) {
    const placed = [...new Set(rows.map((r) => r.districtId).filter((x): x is string => x !== null))];
    const e = await client.query<EmptyDistrict>(
      `select d.id::text as id, d.code,
              case when held.voting is null then 'vacant' when not held.voting then 'delegate' else 'no_cast' end as why
         from core.districts d
         left join lateral (
           select bool_or(r.voting) as voting from core.person_roles r
            where r.district_id = d.id and r.chamber_id = d.chamber_id
              and r.start_date <= $3::date and (r.end_date is null or r.end_date > $3::date)) held on true
        where d.chamber_id = $1 and d.plan_year = $2 and d.kind = 'base'
          and d.id <> all($4::uuid[])
        order by d.code`,
      [h.chamberId, h.planYear, h.votedOn, placed],
    );
    empty = e.rows;
  }
  return {
    chamberId: h.chamberId,
    source: mapSource(h.chamberId, h.kind),
    bbox: h.bbox && h.bbox.length === 4 ? h.bbox.map(Number) : null,
    // The Senate draws states, which have no plan.
    current: senate ? true : h.current === true,
    seats: rows.map((r) => {
      const state = r.state?.trim().toUpperCase() || null;
      return {
        personId: r.personId,
        name: shortName(r.given, r.family, r.printed),
        title,
        party: r.party,
        position: r.position,
        district: senate ? state : r.district,
        unit: senate ? (state ? state.toLowerCase() : null) : r.districtId,
        unitName: senate ? state : r.districtName,
      };
    }),
    empty,
  };
}
