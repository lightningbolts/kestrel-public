// K-40: public chamber charts and vote detail (decision 0048). The hover bubble's placement and
// clamping, the seat words and links it reads, the "5 of 58 Democrats" legend, the makeup chart's
// query string, and the public readers against seeded members: the same seats and party breaks
// as the workspace, with party unity left out.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { SeatChart } from "@/components/SeatChart";
import { VotePanel } from "@/components/VotePanel";
import { EverySeat, filterRoll, FullRollCall, rollCount } from "@/components/VoteDetail";
import { PartyGroups } from "@/components/PartyGroups";
import { makeupTarget, parseMakeup, type Legislature } from "@/lib/data/directory";
import { loadCommittee } from "@/lib/data/pageLoads";
import { chamberIdFor, chamberMakeup, publicVotePage, voteHead, voteReplacement, voteSeats } from "@/lib/data/votePage";
import {
  CHAMBER_MODES,
  legend,
  legendText,
  placeBubble,
  PUBLIC_CHAMBER_MODES,
  seatData,
  seatHref,
  seatLabel,
  seatParts,
  VOTE_MODES,
  type Seat,
} from "@/lib/seats";
import { admin, tag, webClient } from "./fixtures";

const ID = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";

function seat(over: Partial<Seat> = {}): Seat {
  return {
    key: "k",
    personId: ID,
    name: "J. Doe",
    title: "Rep.",
    party: "Democratic",
    district: "12",
    position: null,
    brokeWithParty: false,
    committeeKind: "policy",
    tenureYears: 4,
    termYears: 2,
    unity: null,
    onCommittee: null,
    chair: false,
    ...over,
  };
}

describe("the hover bubble's place", () => {
  const chart = { width: 600, height: 300 };
  const bubble = { width: 200, height: 50 };
  const dot = (x: number, y: number) => ({ left: x - 5, top: y - 5, width: 10, height: 10 });

  it("centers the bubble above the dot, with the pointer on the dot", () => {
    const at = placeBubble(dot(300, 200), bubble, chart);
    expect(at).toEqual({ left: 200, top: 200 - 5 - 8 - 50, side: "above", pointer: 100 });
  });

  it("flips below a dot near the top edge", () => {
    const at = placeBubble(dot(300, 20), bubble, chart);
    expect(at.side).toBe("below");
    expect(at.top).toBe(20 + 5 + 8);
  });

  it("slides along the left and right edges, the pointer still over the dot", () => {
    const left = placeBubble(dot(30, 200), bubble, chart);
    expect(left.left).toBe(0);
    expect(left.pointer).toBe(30);
    const right = placeBubble(dot(590, 200), bubble, chart);
    expect(right.left).toBe(400);
    expect(right.pointer).toBe(190);
  });

  it("keeps the pointer off the bubble's corners at the very edge", () => {
    expect(placeBubble(dot(2, 200), bubble, chart).pointer).toBe(10);
    expect(placeBubble(dot(599, 200), bubble, chart).pointer).toBe(190);
  });

  it("never leaves the chart, even when there is no room above or below", () => {
    for (const [x, y] of [
      [0, 0],
      [600, 300],
      [300, 150],
      [5, 295],
    ] as const) {
      for (const size of [bubble, { width: 640, height: 80 }, { width: 120, height: 400 }]) {
        const at = placeBubble(dot(x, y), size, chart);
        expect(at.left).toBeGreaterThanOrEqual(0);
        expect(at.top).toBeGreaterThanOrEqual(0);
        if (size.width <= chart.width) expect(at.left + size.width).toBeLessThanOrEqual(chart.width);
        if (size.height <= chart.height) expect(at.top + size.height).toBeLessThanOrEqual(chart.height);
        expect(at.pointer).toBeGreaterThanOrEqual(0);
        expect(at.pointer).toBeLessThanOrEqual(size.width);
      }
    }
  });

  it("stays above when neither side fits, pinned to the top", () => {
    const at = placeBubble(dot(300, 150), { width: 100, height: 200 }, chart);
    expect(at.side).toBe("above");
    expect(at.top).toBe(0);
  });
});

describe("seat words and links", () => {
  it("names the member, party, district, and position, and the extras in order", () => {
    const s = seat({ position: "excused", brokeWithParty: true, chair: true });
    expect(seatParts(s)).toEqual({
      who: "Rep. J. Doe",
      suffix: "D-12",
      party: "dem",
      details: ["Excused", "broke with party", "chair"],
    });
    expect(seatLabel(s)).toBe("Rep. J. Doe (D-12): Excused, broke with party, chair");
    expect(seatLabel(seat())).toBe("Rep. J. Doe (D-12)");
  });

  it("links a seat to the member's page only for a known person", () => {
    expect(seatHref(seat())).toBe(`/people/${ID}`);
    expect(seatHref(seat({ personId: null }))).toBeNull();
    expect(seatHref(seat({ personId: "../admin" }))).toBeNull();
  });

  it("gives the bubble its own attributes, with the details in sentence case", () => {
    expect(seatData(seat({ position: "nay", brokeWithParty: true }))).toEqual({
      "data-seat": "",
      "aria-label": "Rep. J. Doe (D-12): Nay, broke with party",
      "data-who": "Rep. J. Doe",
      "data-suffix": "D-12",
      "data-party": "dem",
      "data-detail": "Nay, broke with party",
      "data-href": `/people/${ID}`,
    });
    const bare = seatData(seat({ personId: null, party: null, chair: true }));
    expect(bare["data-href"]).toBeUndefined();
    expect(bare["data-suffix"]).toBeUndefined();
    expect(bare["data-detail"]).toBe("Chair");
  });

  it("draws linked seats as links and the rest as images, each still focusable and labeled", () => {
    const html = renderToStaticMarkup(
      <SeatChart seats={[seat({ key: "a" }), seat({ key: "b", personId: null, name: "B. Roe", party: "Republican" })]} mode="party" label="Seats" />,
    );
    expect(html).toContain(`data-href="/people/${ID}"`);
    expect(html.match(/role="link"/g)).toHaveLength(1);
    expect(html.match(/role="img"/g)).toHaveLength(1);
    expect(html.match(/tabindex="0"/g)).toHaveLength(2);
    // The bubble is drawn only on hover or focus; the live caption is there from the start.
    expect(html).not.toContain("seat-bubble");
    expect(html).toContain('aria-live="polite"');
  });
});

describe("legend counts", () => {
  const seats = [
    ...Array.from({ length: 5 }, (_, i) => seat({ key: `d${i}`, onCommittee: i < 2 })),
    ...Array.from({ length: 3 }, (_, i) => seat({ key: `r${i}`, party: "Republican", onCommittee: i < 1 })),
  ];

  it("counts each row, and with a committee picked reads like 2 of 5 Democrats", () => {
    const rows = legend(seats, "party");
    expect(rows.map(legendText)).toEqual([
      { label: "Democrats", count: "2 of 5" },
      { label: "Republicans", count: "1 of 3" },
    ]);
    const html = renderToStaticMarkup(<SeatChart seats={seats} mode="party" label="Seats" ring="chair" />);
    expect(html.replace(/<[^>]+>/g, "")).toContain("2 of 5 Democrats");
  });

  it("gives plain counts with no committee picked", () => {
    const rows = legend(
      seats.map((s) => ({ ...s, onCommittee: null })),
      "party",
    );
    expect(rows.map((r) => [r.label, r.count, r.highlighted])).toEqual([
      ["Democrats", 5, null],
      ["Republicans", 3, null],
    ]);
  });

  it("keeps party unity off the public chamber modes only", () => {
    expect(PUBLIC_CHAMBER_MODES.map((m) => m.value)).toEqual(["party", "committee", "tenure"]);
    expect(CHAMBER_MODES.map((m) => m.value)).toContain("unity");
  });
});

describe("the makeup chart's query string", () => {
  const legs: Legislature[] = [
    { abbr: "us", name: "U.S. Congress", members: 535, chambers: ["lower", "upper"] },
    { abbr: "ne", name: "Nebraska", members: 49, chambers: ["upper"] },
    { abbr: "wa", name: "Washington", members: 147, chambers: ["lower", "upper"] },
  ];

  it("defaults to the House, colored by party, with no committee", () => {
    expect(parseMakeup({})).toEqual({ side: "lower", color: undefined, committee: null });
    expect(parseMakeup({ makeup: "upper", color: "tenure", committee: ID.toUpperCase() })).toEqual({
      side: "upper",
      color: "tenure",
      committee: ID,
    });
    expect(parseMakeup({ makeup: "joint", committee: "x'; drop" }).committee).toBeNull();
  });

  it("shows Washington when no legislature is chosen, and a one-house legislature's only chamber", () => {
    expect(makeupTarget(legs, null, "lower", "wa")).toEqual({ leg: legs[2], side: "lower" });
    expect(makeupTarget(legs, legs[1]!, "lower", "wa")).toEqual({ leg: legs[1], side: "upper" });
    expect(makeupTarget(legs, legs[0]!, "upper", "wa")).toEqual({ leg: legs[0], side: "upper" });
    expect(makeupTarget([], null, "lower", "wa")).toBeNull();
  });
});

let web: Client;

beforeAll(async () => {
  web = await webClient();
});

afterAll(async () => {
  await web?.end();
});

describe("public chamber and vote reads", () => {
  const t = tag();
  const abbr = `y${t.slice(0, 6)}`;
  const jid = `ocd-jurisdiction/country:us/state:k40-${t}/government`;
  const lower = `k40-${t}-lower`;
  const upper = `k40-${t}-upper`;
  const ids: Record<string, string> = {};
  let sessionId = "";
  let committeeId = "";
  let voteId = "";
  let billId = "";

  beforeAll(async () => {
    const c = await admin();
    try {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'state', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [jid, `K40 state ${t}`, abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
         ($1, $3, 'lower', 'House of Representatives', 'Representative', 5),
         ($2, $3, 'upper', 'Senate', 'Senator', 3)`,
        [lower, upper, jid],
      );
      sessionId = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11') returning id`,
          [jid],
        )
      ).rows[0]!.id;
      const members: [string, string, string, string][] = [
        // key, given, family, party
        ["moreno", "Anna", "Moreno", "Democratic"],
        ["lee", "Ben", "Lee", "Democratic"],
        ["kim", "Cy", "Kim", "Democratic"],
        ["park", "Cara", "Park", "Republican"],
        ["diaz", "Eve", "Diaz", "Republican"],
      ];
      for (const [i, [key, given, family, party]] of members.entries()) {
        ids[key] = (
          await c.query<{ id: string }>(
            // No first_session_id: no loader sets it, so tenure must come from recorded roles.
            `insert into core.people (full_name, sort_name, given_name, family_name)
             values ($1, $2, $3, $4) returning id`,
            [`${given} ${family} ${t}`, `${family}, ${given} ${t}`, given, family],
          )
        ).rows[0]!.id;
        await c.query(
          `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, $3, '2025-01-13')`,
          [ids[key], lower, party],
        );
        void i;
      }
      // Moreno has served without a break since January 2019: an earlier term ends the day the
      // current one starts. (The seats started in 2025, so they are held today: decision 0470.)
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)
         values ($1, $2, 'Democratic', '2019-01-14', '2025-01-13')`,
        [ids.moreno, lower],
      );
      billId = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                   identifier, title, stage, content_hash, changed_at)
           values ($1, $2, $3, 'HB', 1400, 'HB 1400', 'Concerning housing', 'passed_origin', '\\x00', now())
           returning id`,
          [jid, sessionId, lower],
        )
      ).rows[0]!.id;
      committeeId = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name, kind) values ($1, $2, 'Housing', 'policy') returning id`,
          [jid, lower],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.committee_members (committee_id, person_id, session_id, role) values
         ($1, $2, $4, 'chair'), ($1, $3, $4, 'member')`,
        [committeeId, ids.moreno, ids.park, sessionId],
      );
      voteId = (
        await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                   record_kind, result, reported_counts, counts_match, source_key)
           values ($1, $2, $4, '2027-02-20', 'Final passage', 'passage', 'majority_elected', 'roll_call',
                   'pass', '{}', null, $3) returning id`,
          [sessionId, lower, `k40-${t}-vote`, billId],
        )
      ).rows[0]!.id;
      // Democrats 2 aye and 1 nay (Kim breaks), Republicans 1 aye and 1 nay (a tie: no majority).
      await c.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote) values
         ($1, $2, 'Moreno', 'aye', 'Democratic', '15'), ($1, $3, 'Lee', 'aye', 'Democratic', '3'),
         ($1, $4, 'Kim', 'nay', 'Democratic', '1'), ($1, $5, 'Park', 'aye', 'Republican', '9'),
         ($1, $6, 'Diaz', 'nay', 'Republican', '12')`,
        [voteId, ids.moreno, ids.lee, ids.kim, ids.park, ids.diaz],
      );
      // A roll call stored with official totals and no named casts.
      await c.query(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, result, reported_counts, counts_match, source_key)
         values ($1, $2, $4, '2027-02-10', 'Second reading', 'other', 'majority_voting', 'roll_call',
                 'pass', '{"yea": 52, "no": 46}', null, $3)`,
        [sessionId, lower, `k40-${t}-totals`, billId],
      );
    } finally {
      await c.end();
    }
  });

  /** Stands in for kestrel_ml.members: this session's party unity, by core.party_unity's rules. */
  async function storeUnity() {
    const c = await admin();
    try {
      await c.query(
        `insert into ml.member_party_unity (person_id, session_id, chamber_id, jurisdiction_id,
                                            with_party, eligible, broke_with_party)
         select person_id, session_id, chamber_id, $2, with_party, eligible, broke_with_party
           from core.party_unity where session_id = $1`,
        [sessionId, jid],
      );
    } finally {
      await c.end();
    }
  }

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from ml.member_party_unity where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.vote_casts where vote_id = $1", [voteId]);
      await c.query("delete from core.votes where session_id = $1", [sessionId]);
      await c.query("delete from core.bills where id = $1", [billId]);
      await c.query("delete from core.committee_members where committee_id = $1", [committeeId]);
      await c.query("delete from core.committees where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.person_roles where chamber_id in ($1, $2)", [lower, upper]);
      await c.query("delete from core.people where full_name like $1", [`% ${t}`]);
      await c.query("delete from core.sessions where id = $1", [sessionId]);
      await c.query("delete from core.chambers where jurisdiction_id = $1", [jid]);
      await c.query("delete from core.jurisdictions where id = $1", [jid]);
    } finally {
      await c.end();
    }
  });

  it("finds a legislature's House and Senate", async () => {
    expect(await chamberIdFor({ client: web }, abbr, "lower")).toBe(lower);
    expect(await chamberIdFor({ client: web }, abbr, "upper")).toBe(upper);
    expect(await chamberIdFor({ client: web }, "zz", "lower")).toBeNull();
  });

  it("leads a retired copy of the roll call to the row that replaced it", async () => {
    const c = await admin();
    try {
      const copy = (
        await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                   record_kind, result, reported_counts, source_key, removed_at, replaced_by)
           values ($1, $2, $4, '2027-02-20', 'Final passage', 'passage', 'majority_elected', 'roll_call',
                   'pass', '{"yes": 3, "no": 2}', $3, now(), $5) returning id`,
          [sessionId, lower, `k40-${t}-copy`, billId, voteId],
        )
      ).rows[0]!.id;
      try {
        expect(await voteReplacement({ client: web }, copy)).toBe(voteId);
        expect(await voteReplacement({ client: web }, voteId)).toBeNull(); // a live row
        expect(await voteHead({ client: web }, copy)).toBeNull(); // the copy itself is not shown
      } finally {
        await c.query("delete from core.votes where id = $1", [copy]);
      }
    } finally {
      await c.end();
    }
  });

  it("reads the vote's seats with the same party breaks as core.vote_cast_flags, and no unity", async () => {
    const page = await publicVotePage({ client: web }, voteId, null);
    expect(page).not.toBeNull();
    const broke = page!.seats.filter((s) => s.brokeWithParty).map((s) => s.name);
    expect(broke).toEqual(["C. Kim"]);
    const c = await admin();
    try {
      const flags = await c.query<{ person_id: string; broke_with_party: boolean; party_majority: string | null }>(
        "select person_id, broke_with_party, party_majority from core.vote_cast_flags where vote_id = $1",
        [voteId],
      );
      for (const f of flags.rows) {
        const s = page!.seats.find((x) => x.personId === f.person_id)!;
        expect(s.brokeWithParty).toBe(f.broke_with_party);
        expect(s.partyMajority).toBe(f.party_majority);
      }
    } finally {
      await c.end();
    }
    for (const s of page!.seats) {
      expect(s.unity).toBeNull();
      expect(s.breaksThisSession).toBe(0);
      expect(seatHref(s)).toBe(`/people/${s.personId}`);
    }
    // The workspace read keeps unity and the session's break count, read from what
    // kestrel_ml.members stored (K-462, decision 0515), never worked out on open: before the
    // job has counted the session there is none.
    const head = (await voteHead({ client: web }, voteId))!;
    const before = await voteSeats({ client: web }, head, null);
    expect(before.every((s) => s.unity === null && s.breaksThisSession === 0)).toBe(true);
    await storeUnity();
    const full = await voteSeats({ client: web }, head, null);
    expect(full.find((s) => s.personId === ids.kim)?.breaksThisSession).toBe(1);
    expect(full.find((s) => s.personId === ids.kim)?.unity).toBe(0);
    expect(full.find((s) => s.personId === ids.moreno)?.unity).toBe(1);
    // The workspace chamber page reads the same rows for the chamber's current session.
    const makeup = (await chamberMakeup({ client: web }, lower, null, { unity: true }))!;
    expect(makeup.seats.find((s) => s.personId === ids.kim)?.unity).toBe(0);
    expect(makeup.seats.find((s) => s.personId === ids.kim)?.breaksThisSession).toBe(1);
    expect(full.map((s) => [s.key, s.brokeWithParty])).toEqual(page!.seats.map((s) => [s.key, s.brokeWithParty]));
  });

  it("filters the roll call and counts each filter from the same rows", async () => {
    const page = (await publicVotePage({ client: web }, voteId, null))!;
    expect(rollCount(page.seats, "aye")).toBe(3);
    expect(rollCount(page.seats, "broke")).toBe(1);
    expect(filterRoll(page.seats, "all", "moreno").map((s) => s.name)).toEqual(["A. Moreno"]);
    expect(filterRoll(page.seats, "all", "12").map((s) => s.name)).toEqual(["E. Diaz"]);
  });

  it("finds a member in the roll call by full name, given name, or chart label", async () => {
    const page = (await publicVotePage({ client: web }, voteId, null))!;
    const names = (q: string) => filterRoll(page.seats, "all", q).map((s) => s.name);
    expect(names("Anna Moreno")).toEqual(["A. Moreno"]);
    expect(names("anna")).toEqual(["A. Moreno"]);
    expect(names("A. Moreno")).toEqual(["A. Moreno"]);
    expect(names("Anna Kim")).toEqual([]);
    expect(page.seats.find((s) => s.name === "A. Moreno")?.fullName).toBe(`Anna Moreno ${t}`);
  });

  it("reads tenure from recorded roles, unbroken service in the chamber", async () => {
    const page = (await publicVotePage({ client: web }, voteId, null))!;
    // 2019-01-14 to the vote on 2027-02-20 is eight whole years; a member seated in 2025 has two.
    expect(page.seats.find((s) => s.personId === ids.moreno)?.tenureYears).toBe(8);
    expect(page.seats.find((s) => s.personId === ids.kim)?.tenureYears).toBe(2);
    const m = (await chamberMakeup({ client: web }, lower, null, { unity: false }))!;
    expect(m.seats.find((s) => s.personId === ids.moreno)?.tenureYears).toBeGreaterThanOrEqual(5);
  });

  it("lists other votes with official totals when no member is named", async () => {
    const page = (await publicVotePage({ client: web }, voteId, null))!;
    expect(page.others.map((o) => [o.motion, o.aye, o.nay])).toEqual([["Second reading", 52, 46]]);
  });

  it("keeps the other form's settings when the committee or search form is sent", async () => {
    const page = (await publicVotePage({ client: web }, voteId, committeeId))!;
    const state = { view: "chamber", color: "vote", committee: committeeId, filter: "nay", q: "kim" };
    const props = {
      head: page.head,
      seats: page.seats,
      base: `/votes/${voteId}`,
      href: (over: Record<string, string | null>) => `/votes/${voteId}?committee=${over.committee ?? ""}`,
      state,
    };
    const inputs = (html: string, form: number) =>
      Object.fromEntries(
        [
          ...html
            .split("<form")[form]!
            .split("</form>")[0]!
            .matchAll(/<input[^>]*name="([^"]+)"(?:[^>]*value="([^"]*)")?|<select[^>]*name="([^"]+)"[\s\S]*?<option value="([^"]*)" selected=""/g),
        ].map((m) => [m[1] ?? m[3], m[2] ?? m[4] ?? ""]),
      );
    const seatsHtml = renderToStaticMarkup(
      <EverySeat
        {...props}
        tiles={page.tiles}
        split={page.split}
        committees={page.committees}
        picked={committeeId}
        view="chamber"
        mode="vote"
        modes={VOTE_MODES}
      />,
    );
    // With JavaScript off, the server-rendered native select picks the committee and Show sends it
    // (decision 0067); it is the only control named committee.
    expect(seatsHtml).toContain(`<option value="${committeeId}" selected="">Housing</option>`);
    expect(seatsHtml.match(/name="committee"/g)).toHaveLength(1);
    expect(inputs(seatsHtml, 1)).toEqual({ color: "vote", filter: "nay", q: "kim", committee: committeeId });
    const rollHtml = renderToStaticMarkup(<FullRollCall {...props} filter="nay" q="kim" view="chamber" />);
    expect(inputs(rollHtml, 1)).toEqual({ color: "vote", committee: committeeId, filter: "nay", q: "kim" });
  });

  it("makes every grouped-by-party square a focusable, labeled seat that opens the member", async () => {
    const page = (await publicVotePage({ client: web }, voteId, null))!;
    const html = renderToStaticMarkup(<PartyGroups seats={page.seats} />);
    expect(html.match(/data-seat=""/g)).toHaveLength(5);
    expect(html.match(/tabindex="0"/g)).toHaveLength(5);
    expect(html).toContain(`data-href="/people/${ids.kim}"`);
    expect(html).toContain('aria-label="Rep. C. Kim (D-1): Nay, broke with party"');
    expect(html).not.toContain('aria-hidden="true"><span');
  });

  it("highlights a committee on the vote and rings no one off it", async () => {
    const page = (await publicVotePage({ client: web }, voteId, committeeId))!;
    expect(page.picked).toBe(committeeId);
    expect(page.seats.filter((s) => s.onCommittee).map((s) => s.name).sort()).toEqual(["A. Moreno", "C. Park"]);
    expect(page.seats.filter((s) => s.chair).map((s) => s.name)).toEqual(["A. Moreno"]);
    // A committee from nowhere is dropped, not trusted.
    expect((await publicVotePage({ client: web }, voteId, ID))!.picked).toBeNull();
  });

  it("reads the chamber makeup with the committee highlighted, chair marked, and tenure, but no unity", async () => {
    const m = (await chamberMakeup({ client: web }, lower, committeeId, { unity: false }))!;
    expect(m.seats).toHaveLength(5);
    expect(m.picked).toBe(committeeId);
    expect(m.committees.map((c) => c.name)).toEqual(["Housing"]);
    expect(m.seats.every((s) => s.unity === null && s.tenureYears !== null)).toBe(true);
    expect(m.seats.find((s) => s.chair)?.personId).toBe(ids.moreno);
    expect(legend(m.seats, "party").map(legendText)).toEqual([
      { label: "Democrats", count: "1 of 3" },
      { label: "Republicans", count: "1 of 2" },
    ]);
  });

  it("gives the committee page its chamber chart from the shared read", async () => {
    const data = (await loadCommittee(committeeId))!;
    expect(data.committee.chamberId).toBe(lower);
    expect(data.makeup?.picked).toBe(committeeId);
    const html = renderToStaticMarkup(<SeatChart seats={data.makeup!.seats} mode="party" label="Seats" ring="chair" />);
    expect(html.match(/data-seat=""/g)).toHaveLength(5);
    expect(html.match(/opacity="0.18"/g)).toHaveLength(3);
    expect(html).toContain('stroke="var(--ink)"');
  });

  it("links a bill page's roll call to its chamber view", async () => {
    const page = (await publicVotePage({ client: web }, voteId, null))!;
    const casts = page.seats.map((s) => ({
      voteId,
      personId: s.personId,
      name: s.name,
      position: s.position ?? "",
      party: s.party,
      district: s.district,
    }));
    const linked = renderToStaticMarkup(<VotePanel vote={page.head} casts={casts} chamberHref={`/votes/${voteId}#seats`} />);
    expect(linked).toContain(`href="/votes/${voteId}#seats"`);
    expect(linked).toContain("Full roll call");
    const bare = renderToStaticMarkup(<VotePanel vote={page.head} casts={casts} bare />);
    expect(bare).not.toContain("Full roll call");
    expect(bare).not.toContain("Chamber view");
    expect(bare).toContain("3 to 2");
  });
});
