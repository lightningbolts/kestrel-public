import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { dedupeHearings } from "@/lib/hearingRows";
import { plainSnippet } from "@/lib/assistant/client/history";
import { displayBillText } from "@/lib/displayBillText";
import { distinctStatus } from "@/lib/orderStatus";
import { coverageNote } from "@/components/NationalMap";

const read = (file: string) => readFileSync(file, "utf8");

it("keeps small counts qualified and freshness separate", () => {
  expect(coverageNote(36, false)).toMatch(/incomplete/);
  expect(coverageNote(1, false)).toMatch(/incomplete/);
  expect(coverageNote(500, true)).toMatch(/behind/);
  expect(coverageNote(500, false)).toBeNull();
});

it("links rendered dashboard sections and civic choices", () => {
  expect(read("app/(public)/dashboards/[scope]/page.tsx")).toContain('#panel-${name}');
  expect(read("app/(public)/dashboards/(index)/page.tsx")).toContain('["ak", "hi", "pr"]');
  expect(read("app/(public)/civic/page.tsx")).toContain('/civic?state=${s.abbr}');
});

it("merges equivalent room names but preserves different meetings", () => {
  const row = { abbr: "md", startsAt: new Date(), committeeName: "Finance", agendaUrl: null, location: "Joint Committee Room - 117" };
  const alternate = { ...row, location: "Joint Hearing Room (117)" };
  expect(dedupeHearings([row, alternate, { ...row, location: "Room 118" }, { ...alternate, committeeName: "Rules" }])).toHaveLength(3);
  expect(read("app/(public)/hearings/page.tsx")).toContain('className="clamp-3" title={i.title');
});

it("keeps only distinct issuer wording", () => {
  for (const label of ["Active", "Activa", "In effect"]) expect(distinctStatus("In effect", label)).toBe(false);
  expect(distinctStatus("In effect", "Partially active")).toBe(true);
});

it("spaces prose without changing citations, URLs or marker text", () => {
  expect(displayBillText("misdemeanor.infrastructure.(a6)Next")).toBe("misdemeanor. infrastructure. (a6) Next");
  const literal = "RCW 1.23.456 U.S.C. https://example.gov/test a@agency.gov";
  expect(displayBillText(literal)).toBe(literal);
});

it("separates location actions, aligns seat labels and sizes date fields", () => {
  expect(read("components/AddressForm.tsx")).toContain("location-actions");
  expect(read("app/styles/votes.css")).toMatch(/\.seat-bar \.view-switch \{[^}]*align-items: flex-start/);
  expect(read("app/styles/bills.css")).toMatch(/\.date-range \.date-pick \{[^}]*flex: 1 1 120px; min-width: 0/); // K-946: the two dates sit side by side
  expect(read("components/TrackButton.tsx")).toContain('title="Sign in to track this bill"');
  expect(read("app/(public)/people/[id]/page.tsx")).toContain("record.stats.voted");
});

it("strips complete and truncated Markdown links from chat snippets and dedupes hearings with agendas", () => {
  expect(plainSnippet("**Nay:** [H.R. 185: Epstein Files Transparency Act II](https://kestrel.joinclick")).toBe(
    "Nay: H.R. 185: Epstein Files Transparency Act II",
  );
  const base = { abbr: "mo", startsAt: new Date("2026-12-21T16:00:00Z"), committeeName: "Public Employee Retirement", location: "Joint Committee Room - 117", agendaUrl: null };
  const withAgenda = { ...base, location: "Joint Hearing Room (117)", agendaUrl: "https://mo.gov/agenda" };
  const merged = dedupeHearings([base, withAgenda]);
  expect(merged).toHaveLength(1);
  expect(merged[0]?.agendaUrl).toBe("https://mo.gov/agenda");
});
