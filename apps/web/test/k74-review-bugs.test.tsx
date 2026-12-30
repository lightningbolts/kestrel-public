// K-74: the confirmed bugs from the Neon re-review of current main
// (docs/reviews/2026-11-23-neon-rereview-main.md). Each case states the broken behavior it guards.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Cast, Vote } from "@/lib/data/bills";
import type { Seat } from "@/lib/seats";
import { formerTitle } from "@/lib/format";
import { PartyGroups } from "@/components/PartyGroups";
import { VotePanel } from "@/components/VotePanel";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

function vote(over: Partial<Vote> = {}): Vote {
  return {
    id: "v1",
    chamberId: "wa-lower",
    chamberName: "House",
    chamberSeats: 98,
    committeeName: "Housing",
    votedOn: "2026-02-03",
    motion: "Do pass",
    motionKind: "committee",
    threshold: "simple",
    recordKind: "committee_report",
    result: "pass",
    reportedCounts: {},
    countsMatch: null,
    adapter: "wa-leg",
    asOf: null,
    ...over,
  };
}

const cast = (position: string, name = "J. Doe"): Cast => ({
  voteId: "v1",
  personId: null,
  name,
  position,
  party: "Democratic",
  district: "12",
});

function seat(over: Partial<Seat>): Seat {
  return {
    key: "k",
    personId: null,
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

describe("committee report signatures (AGENTS rule 9)", () => {
  it("lists signatures, never a roll call of votes", () => {
    const html = renderToStaticMarkup(<VotePanel vote={vote()} casts={[cast("do_pass"), cast("do_not_pass", "A. Roe")]} />);
    expect(html).toContain("Committee signatures (2)");
    expect(html).toContain("<th>Signature</th>");
    expect(html).not.toContain("Full roll call");
    expect(html).not.toContain("<th>Vote</th>");
  });

  it("draws no empty disclosure when no signature is recorded", () => {
    const html = renderToStaticMarkup(<VotePanel vote={vote()} casts={[]} />);
    expect(html).toContain("none recorded");
    expect(html).not.toContain("<details");
  });
});

describe("party rows count like the result box", () => {
  it("keeps paired votes out of the aye and nay counts", () => {
    const html = renderToStaticMarkup(
      <PartyGroups
        seats={[
          seat({ key: "a", position: "aye" }),
          seat({ key: "b", position: "paired_aye" }),
          seat({ key: "c", position: "paired_nay" }),
          seat({ key: "d", position: "nay" }),
        ]}
      />,
    );
    expect(html).toContain("1 aye, 1 nay, 2 not voting");
  });
});

describe("former titles", () => {
  it("keeps U.S. in capitals", () => {
    expect(formerTitle("U.S. Senator")).toBe("Former U.S. Senator");
    expect(formerTitle("U.S. Representative")).toBe("Former U.S. Representative");
  });

  it("lowers a state title", () => {
    expect(formerTitle("State Senator")).toBe("Former state senator");
  });

  it("is the only former-title wording on profile and panel", () => {
    for (const path of ["app/(public)/people/[id]/page.tsx", "components/PanelViews.tsx"]) {
      expect(read(path)).toContain("formerTitle(role)");
      expect(read(path)).not.toContain("Former ${role.toLowerCase()}");
    }
  });
});

describe("plurals on dashboards", () => {
  it("says 1 bill, not 1 bills", () => {
    // The district map's SVG tooltip is gone (K-27); its counts are bare numbers in the table, so
    // the check is that no count is followed by a hand-written plural.
    expect(read("app/(public)/dashboards/districts/[map]/page.tsx")).not.toMatch(/\$\{[^}]*\} bills/);
    const panels = read("components/DashboardPanels.tsx");
    // K-322: the words follow the value as shown, so 0.96 actions a week reads "1 action".
    // K-460: the summary's count noun follows the bill type (one or many, k460-summary-type-noun).
    for (const word of ["showsOne(intro) ? one : many", 'showsOne(pace) ? "action"', 'showsOne(days) ? "day"']) {
      expect(panels).toContain(word);
    }
  });
});

describe("client guests", () => {
  const settings = read("app/w/[ws]/settings/page.tsx");

  it("lets an owner or admin remove a client guest", () => {
    expect(settings).toContain('const canRemove = ws.canManage && !you && (m.role !== "owner" || ws.role === "owner");');
    expect(settings).toContain('const controls = canRemove && m.role !== "guest";');
    // K-435 (decision 0493): the form runs in place, so it is an ActionForm that hides the row.
    expect(settings).toMatch(/\{canRemove \? \(\s*<ActionForm remove action=\{removeMemberAction/);
  });

  it("gives a guest no Members link, and no admin notice or zero count by URL", () => {
    expect(read("app/w/[ws]/layout.tsx")).toMatch(/ws\.role !== "guest" \? \(\s*<NavLink className="item" href=\{`\$\{base\}\/settings`\} except=/);
    expect(settings).toContain('const guest = ws.role === "guest";');
    expect(settings).toContain("{!ws.canManage && !guest ? (");
    expect(settings).toContain("aside={guest ? null : formatCount(data.members.length)}");
    expect(read("app/w/[ws]/settings/alerts/page.tsx")).toContain(
      'aside={ws.role === "guest" ? null : formatCount(people.length)}',
    );
  });

  it("cannot send a guest invitation with no client to read", () => {
    const form = read("app/w/[ws]/settings/InviteForm.tsx");
    expect(form).toContain('const blocked = role === "guest" && clients.length === 0;');
    // K-324: SubmitButton adds the pending state itself; the form adds only `blocked`.
    expect(form).toContain('<SubmitButton className="btn primary" disabled={blocked}>');
  });
});

describe("links and names that pointed the wrong way", () => {
  it("names each list a report covers for every role", () => {
    const reports = read("app/w/[ws]/reports/(index)/page.tsx");
    expect(reports).toContain("const tree = await folderTree(tx);");
    expect(reports).not.toContain("tx.ws.canEdit ? await folderTree(tx)");
  });

  it("sends a turned-off email alert to Your alerts and a Slack one to Slack alerts", () => {
    const page = read("app/unsubscribe/[token]/page.tsx");
    expect(page).toContain("/settings/alerts`}>Your alerts</a>");
    expect(page).toContain("/settings/slack`}>Slack alerts</a>");
    expect(page).not.toContain("/settings`}>workspace settings</a>");
  });

  it("opens a seat in the side panel, with a page load only where there is no panel", () => {
    const keys = read("components/SeatKeys.tsx");
    expect(keys).toContain("useOptionalSidePanel()");
    expect(keys).toContain("if (!panel?.open(href, seat as HTMLElement))");
  });
});

describe("how your legislators voted", () => {
  const bill = read("app/(public)/bills/[state]/[session]/[id]/page.tsx");

  it("tells a reader from another state that their legislators do not vote on the bill", () => {
    expect(bill).toContain('shared.bill.abbr !== "us"');
    expect(bill).toContain("so your legislators do not");
  });

  it("marks a legislator in the other chamber as such", () => {
    expect(read("components/VoteGridTable.tsx")).toContain('aria-label="Different chamber"');
  });
});

describe("compare", () => {
  it("shows one pending notice after a request, not two", () => {
    expect(read("app/(public)/compare/page.tsx")).toContain('query.asked === "queued" || query.asked === "open" ? null');
  });
});
