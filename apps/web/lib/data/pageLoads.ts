// The shared reads behind the public person, committee, and bill pages (decision 0035). The pages
// and the side panel (lib/actions/panel.tsx, decision 0042) both call these, so a panel and the
// full page it opens share one cache entry. Nothing here may depend on a user, a workspace, or a
// cookie. `cache` lets a page's title and body share one read per request.
import type { ClientBase } from "pg";
import { together } from "@/lib/together";
import { perRequest } from "@/lib/requestCache";
import { billTag, personTag, sharedRead, voteTag, type PublicConnection } from "@/lib/cache";
import { chamberIdFor, chamberMakeup, publicVotePage, voteReplacement } from "@/lib/data/votePage";
import {
  committeesFor,
  countSponsoredBills,
  memberById,
  personSurvivor,
  recentVotes,
  scoresFor,
  sourcesFor,
  sponsoredBills,
  sponsorsNotLoaded,
} from "@/lib/data/people";
import {
  billIdByKey,
  committeeById,
  billTermByKey,
  currentSessionForBill,
  latestRead,
  publicBill,
  pastHearings,
  upcomingHearings,
  withPublic,
} from "@/lib/data/public";
import { keysetPage } from "@/lib/paging";
import { memberCasts, type Cast } from "@/lib/data/bills";
import { isBillRoute, sessionParam } from "@/lib/billRoute";
import { knownLegislature } from "@/lib/data/known";
import { billSummaries, billVersions, pickPair, pickVersion, stepCounts, versionDiff, versionText } from "@/lib/data/versions";
import { billStatutes } from "@/lib/data/statutes";
import { detailedSummary, relatedBills, summaryLengths } from "@/lib/data/machineText";
import { billGraph } from "@/lib/data/billGraph";
import { fiscalNotesForBill, fiscalReadForBill } from "@/lib/data/fiscalNotes";
import { textFinal } from "@/lib/data/textRequests";
import { signInsForBill, testimonyReadForBill } from "@/lib/data/testimony";

/** Bills sponsored, per page of a person's profile (design spec section 4). */
export const BILLS_PER_PAGE = 25;

const UUID = /^[0-9a-f-]{36}$/i;

export const loadPerson = perRequest((id: string, billsAfter: string | null) =>
  sharedRead(["person", id, billsAfter], async (client) => {
    // Two groups of reads on two connections at once (K-192): the header and committees on this
    // one, the bills on their own. The recent votes are only in the side panel, which reads them
    // through loadPersonVotes; the page has its own voting record (K-325).
    const [head, sponsored] = await Promise.all([
      (async () => {
        const m = await memberById(client, id);
        if (!m) return null;
        const committees = (await committeesFor(client, [id])).get(id) ?? [];
        const committeeSources = await sourcesFor(client, committees.map((c) => c.adapter), [m.jurisdictionId]);
        const scores = await scoresFor(client, id);
        // An empty panel cites the legislature's newest read (Neon N-04).
        const lastRead = await latestRead(client, m.jurisdictionId);
        return { m, committees, committeeSources, scores, lastRead };
      })(),
      withPublic(async (c) => {
        const billPage = keysetPage(await sponsoredBills(c, id, BILLS_PER_PAGE + 1, billsAfter), BILLS_PER_PAGE);
        const billTotal = await countSponsoredBills(c, id);
        return { billPage, billTotal };
      }),
    ]);
    if (!head) return null;
    const { m, committees, committeeSources, scores, lastRead } = head;
    const { billPage, billTotal } = sponsored;
    // Each panel's sources, read in the member's own legislature (decision 0393).
    const billSources = await sourcesFor(client, billPage.rows.map((b) => b.adapter), [m.jurisdictionId]);
    // A member with no bills where the sponsor records are not loaded says so instead of "no
    // bills" (F-04, decision 0115).
    const sponsorsMissing = billTotal === 0 && (await sponsorsNotLoaded(client, [m.jurisdictionId])).size > 0;
    return {
      m,
      committees,
      bills: billPage.rows,
      moreBills: billPage.more,
      billTotal,
      scores,
      billSources,
      committeeSources,
      lastRead: lastRead ? { adapter: lastRead.adapter, asOf: lastRead.asOf } : null,
      sponsorsMissing,
    };
  }, { tags: [personTag(id)] }),
);

/** A member's 15 most recent votes and their sources, for the side panel only (K-325). */
export const loadPersonVotes = perRequest((id: string, jurisdictionId: string) =>
  sharedRead(
    ["person-votes", id, jurisdictionId],
    async (client) => {
      const votes = await recentVotes(client, [id], 15);
      const voteSources = await sourcesFor(client, votes.map((v) => v.adapter), [jurisdictionId]);
      return { votes, voteSources };
    },
    { tags: [personTag(id)] },
  ),
);

/** Past hearings a committee page lists (K-450). */
export const COMMITTEE_PAST_HEARINGS = 10;

export const loadCommittee = perRequest(async (id: string) => {
  if (!UUID.test(id)) return null;
  return sharedRead(["committee", id], async (client) => {
    const committee = await committeeById(client, id);
    if (!committee) return null;
    // This committee's own hearings, read by hearings_committee (K-450): the next 14 days, and its
    // most recent ones that already happened.
    const hearings = await upcomingHearings(client, { committeeId: id, days: 14 });
    const recent = await pastHearings(client, { committeeId: id, limit: COMMITTEE_PAST_HEARINGS });
    // "Members in the chamber" (design spec section 6): the chamber with this committee picked.
    // A joint committee sits in no one chamber, and a committee with no members this session has
    // nothing to highlight, so neither gets the chart.
    const makeup = committee.chamberId ? await chamberMakeup({ client }, committee.chamberId, id, { unity: false }) : null;
    return { committee, hearings, recent, makeup: makeup && makeup.picked === id ? makeup : null };
  });
});

/** The public vote page (K-40): the vote, every seat, party breaks, and other votes on the bill. */
export const loadVotePage = perRequest(async (id: string, on?: PublicConnection) => {
  if (!UUID.test(id)) return null;
  return sharedRead(
    // "vote-page-2": the entry gained the voters' committee seats and dropped the committee from its
    // key, since the page highlights a committee from them in place (K-326); older entries are not read.
    // "vote-page-3": the committee seats became seat indexes per committee, and other votes name
    // their committee (K-340, decision 0412).
    ["vote-page-3", id.toLowerCase()],
    (client) => readVotePage(client, id),
    { tags: [voteTag(id)], on, pipeline: true },
  );
});

/** What loadVotePage keeps, read on `client`. */
export async function readVotePage(client: ClientBase, id: string) {
  // The head names the bill's address and the session for the crumbs and title: one read of
  // the vote, not a second read with every cast (K-325).
  const body = await publicVotePage({ client }, id, null);
  if (!body) return null;
  const { head } = body;
  const vote = {
    abbr: head.abbr,
    sessionName: head.sessionName,
    motion: head.motion,
    billIdentifier: head.billLabel,
    billTitle: head.billTitle,
    billPath: head.billPath,
  };
  return { vote, ...body };
}

// A merged profile with no roles points at the survivor; the person page redirects (decision 0107).
export const loadPersonSurvivor = perRequest(async (id: string) => {
  if (!UUID.test(id)) return null;
  return sharedRead(["person-merged", id.toLowerCase()], (client) => personSurvivor(client, id), {
    tags: [personTag(id)],
  });
});

// A retired copy of a roll call points at the row that replaced it; the vote page redirects.
export const loadVoteReplacement = perRequest(async (id: string) => {
  if (!UUID.test(id)) return null;
  return sharedRead(["vote-replaced", id.toLowerCase()], (client) => voteReplacement({ client }, id), {
    tags: [voteTag(id)],
  });
});

/**
 * "Makeup of the legislature" on the legislators index (design spec section 6): one chamber of
 * one legislature, with one committee highlighted or none. Null when it has no such chamber.
 */
/**
 * A chamber's makeup for the people page's chart: one entry per chamber, with every committee's
 * seats, so each committee highlight is drawn from it, on the server and in place in the browser
 * (K-427, decision 0485). "makeup-2": the committee left the key, which made every new pick a cold
 * read of the whole chamber.
 */
export const loadMakeup = perRequest(async (abbr: string, side: "lower" | "upper") =>
  sharedRead(["makeup-2", abbr, side], async (client) => {
    const chamberId = await chamberIdFor({ client }, abbr, side);
    return chamberId ? chamberMakeup({ client }, chamberId, null, { unity: false, inPlace: true }) : null;
  }),
);

/** The committee to highlight on a makeup: `committee` when it is one of the chamber's, else none. */
export function makeupPick(makeup: { committees: readonly { id: string }[] }, committee: string | null): string | null {
  const id = committee && UUID.test(committee) ? committee.toLowerCase() : null;
  return id && makeup.committees.some((c) => c.id === id) ? id : null;
}

/** The bill id an address names, or null. */
export async function loadBillId(state: string, rawSession: string, id: string, on?: PublicConnection): Promise<string | null> {
  const session = sessionParam(rawSession);
  // A made-up address finds nothing before any read (decision 0396); with billTermRedirect's same
  // check, every bill route (page, text, embed, and their metadata) is a 404 with no query.
  if (!isBillRoute(state, session, id) || !(await knownLegislature(state))) return null;
  return sharedRead(
    billIdKey(state, session, id),
    (client) => billIdByKey(client, state.toLowerCase(), session, id),
    { on },
  );
}

/** The shared key of an address's bill id; `session` as sessionParam gives it. */
export const billIdKey = (state: string, session: string, id: string) => ["bill-id", state.toLowerCase(), session, id];

// The URL resolves to a bill id first, so the bill's own entry can carry its purge tag.
export const loadBill = perRequest(async (state: string, rawSession: string, id: string) => {
  const billId = await loadBillId(state, rawSession, id);
  if (!billId) return null;
  return sharedRead(["bill", billId], (client) => readBill(client, billId), { tags: [billTag(billId)], pipeline: true });
});

/** What loadBill keeps, read on `client`. */
export async function readBill(client: ClientBase, billId: string) {
  const page = await publicBill(client, billId);
  if (!page) return null;
  // A year of the current term counts as current (decision 0401).
  const current = await currentSessionForBill(client, page.bill.jurisdictionId, billId);
  return { ...page, currentSessionIdentifier: current };
}

/**
 * The casts of the reader's own legislators on a bill's roll calls (K-411), for "How your
 * legislators voted": a few rows, never the chamber's member lists.
 */
export async function loadMemberCasts(billId: string, personIds: string[], on?: PublicConnection): Promise<Cast[]> {
  const ids = [...new Set(personIds.map((p) => p.toLowerCase()))].sort();
  if (ids.length === 0) return [];
  return sharedRead(["bill-member-casts", billId, ids.join(",")], (client) => memberCasts({ client }, billId, ids), {
    tags: [billTag(billId)],
    on,
  });
}

/**
 * Where an address that names a year of a carried-over bill now points (decision 0401): the same
 * page under the term (on the site or the embed card), with `rest` ("" or "/text") and the query
 * string kept, or null when the year's term holds no such bill. Asked only after `loadBill` finds
 * nothing.
 */
export async function billTermRedirect(
  state: string,
  rawSession: string,
  id: string,
  rest: "" | "/text",
  query: Record<string, string | string[] | undefined>,
  base: "/bills" | "/embed/bills" = "/bills",
): Promise<string | null> {
  const session = sessionParam(rawSession);
  if (!isBillRoute(state, session, id) || !(await knownLegislature(state))) return null;
  const abbr = state.toLowerCase();
  const term = await sharedRead(["bill-term", abbr, session, id], (client) => billTermByKey(client, abbr, session, id));
  if (!term) return null;
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    for (const one of Array.isArray(v) ? v : v === undefined ? [] : [v]) search.append(k, one);
  }
  const qs = search.toString();
  return `${base}/${abbr}/${encodeURIComponent(term)}/${id.toLowerCase()}${rest}${qs ? `?${qs}` : ""}`;
}

/** A bill's fiscal notes (spec section 18, decision 0301), and its office's newest read for an empty panel. */
export const loadBillFiscal = perRequest((billId: string, on?: PublicConnection) =>
  sharedRead(
    ["bill-fiscal", billId],
    (client) => readBillFiscal(client, billId),
    { tags: [billTag(billId)], on, pipeline: true },
  ),
);

export async function readBillFiscal(client: ClientBase, billId: string) {
  const [packages, read] = await together([fiscalNotesForBill({ client }, billId), fiscalReadForBill({ client }, billId)]);
  return { packages, read };
}

/** Who signed in on a bill (decision 0524), and its legislature's newest witness list read. */
export const loadBillSignIns = perRequest((billId: string, on?: PublicConnection) =>
  sharedRead(
    ["bill-sign-ins", billId],
    (client) => readBillSignIns(client, billId),
    { tags: [billTag(billId)], on, pipeline: true },
  ),
);

export async function readBillSignIns(client: ClientBase, billId: string) {
  const [hearings, read] = await together([signInsForBill({ client }, billId), testimonyReadForBill({ client }, billId)]);
  return { hearings, read };
}

/** The U.S. Code sections the latest version of a bill changes (K-574). */
export const loadBillStatutes = perRequest((billId: string, versionId: string, on?: PublicConnection) =>
  sharedRead(["bill-statutes", billId, versionId], (client) => billStatutes(client, billId, versionId), {
    tags: [billTag(billId)],
    on,
  }),
);

/** A bill's versions and their stored summaries (decision 0056): the bill page lists them, and the
 * text page picks one to print. */
export const loadBillVersions = perRequest((billId: string) =>
  sharedRead(
    ["bill-versions", billId],
    (client) => readBillVersions(client, billId),
    { tags: [billTag(billId)], pipeline: true },
  ),
);

export async function readBillVersions(client: ClientBase, billId: string) {
  const [versions, summaries] = await together([billVersions({ client }, billId), billSummaries({ client }, billId)]);
  return { versions, summaries };
}

/**
 * The bill text page (decisions 0056 and 0058): the text of one version and the stored diff of one
 * pair. The address picks the version and the pair, but only among this bill's versions with text,
 * so a made-up id never makes a cache entry of its own. The text and the diff are read at once.
 */
export const loadBillText = perRequest(
  async (billId: string, version: string | null, from: string | null, to: string | null) => {
    const base = await loadBillVersions(billId);
    const shown = pickVersion(base.versions, version);
    const pair = pickPair(base.versions, from, to);
    const [text, diff, steps] = await Promise.all([
      shown
        ? sharedRead(["bill-text", billId, shown.id], (client) => versionText({ client }, billId, shown.id), {
            tags: [billTag(billId)],
          })
        : null,
      pair
        ? sharedRead(
            ["bill-diff", billId, pair[0].id, pair[1].id],
            (client) => versionDiff({ client }, billId, pair[0].id, pair[1].id),
            { tags: [billTag(billId)] },
          )
        : null,
      // K-84: the word counts of each step, for the list of versions and steps.
      sharedRead(["bill-steps", billId], (client) => stepCounts({ client }, billId), { tags: [billTag(billId)] }),
    ]);
    // The shown comparison's counts leave out changes that were only a printer's line-end hyphen
    // (K-455), so its step in the list says the same.
    const counted = diff
      ? steps.map((s) =>
          s.fromId === diff.fromId && s.toId === diff.toId
            ? { ...s, wordsAdded: diff.wordsAdded, wordsRemoved: diff.wordsRemoved }
            : s,
        )
      : steps;
    return { ...base, shown, text, pair, diff, steps: counted };
  },
);

/**
 * What the text page says at once about a version with no text (decision 0392): "blocked" on a
 * site Kestrel does not fetch, "unavailable" or "not_answering" when its fetch failed for good,
 * else null and the browser asks for the fetch. Reads only, so a crawler queues nothing.
 */
export const loadTextFinal = perRequest((billId: string, versionId: string) =>
  sharedRead(["text-final", billId, versionId], (client) => textFinal(client, versionId), { tags: [billTag(billId)] }),
);

/** The bill's detailed summary and related bills (K-54, decision 0065), both precomputed. */
export const loadBillMachineText = perRequest((billId: string, on?: PublicConnection) =>
  sharedRead(
    ["bill-machine-text", billId],
    (client) => readBillMachineText(client, billId),
    { tags: [billTag(billId)], on, pipeline: true },
  ),
);

export async function readBillMachineText(client: ClientBase, billId: string) {
  const [detail, related, lengths] = await together([
    detailedSummary({ client }, billId),
    relatedBills({ client }, billId),
    // K-61: the one-sentence, 100-word, and legal-detail summaries of each version.
    summaryLengths({ client }, billId),
  ]);
  return { detail, related, lengths };
}

/** The bill's first ring of connections (K-576, decision 0612), from precomputed link tables. */
export const loadBillGraph = perRequest((billId: string, on?: PublicConnection) =>
  sharedRead(["bill-graph", billId], (client) => billGraph(client, billId), { tags: [billTag(billId)], on }),
);
