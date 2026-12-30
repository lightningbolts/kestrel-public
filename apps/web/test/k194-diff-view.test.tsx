// K-194 (decision 0282): the version comparison view. Any two versions can be picked, each named
// with its date; a scan is marked as never compared; versions with no text are named with links to
// the official text; a pair with no stored diff waits with links to both official texts; the view
// has a sticky toolbar with word counts, the two layouts, the change counter, Previous change and
// Next change, and J and K; each change names its printed page and line in both versions; long
// unchanged runs fold; added and removed words never use party red or blue; and workspace notes
// show on their change and never without the `notes` prop (the public page). Pure renders.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => {} }) }));

import { DiffView, NotesElsewhere, type ViewNote, type ViewNotes } from "@/components/DiffView";
import { VersionDiff, pickLabel } from "@/components/VersionDiff";
import { DiffFetch } from "@/components/TextFetch";
import { FOLD_KEEP, FOLD_MIN, QUOTE_LIMIT, changedWords, foldSegments, hunkKeys, matchNotes, notePlace, placeKey, quoteOf, stepChange } from "@/lib/diffView";
import type { Hunk, Version, VersionDiff as Diff } from "@/lib/data/versions";
import { siteCss } from "./k377-css";

const v = (id: string, label: string, over: Partial<Version> = {}): Version => ({
  id,
  label,
  note: null,
  versionDate: "2026-01-15",
  url: `https://example.test/${id}.pdf`,
  pageCount: 3,
  hasText: true,
  fromScan: false,
  ...over,
});

const words = (n: number, w = "same") => Array.from({ length: n }, () => w).join(" ");

const hunks: Hunk[] = [
  { segments: [["=", "The board shall "], ["-", "consider"], ["+", "adopt"], ["=", " rules."]], old_at: [2, 30], new_at: [2, 31] },
  { segments: [["=", "Within "], ["+", "ninety days"], ["=", " of filing."]], old_at: null, new_at: null },
  { segments: [["=", "Sec. 4. "], ["-", "This act expires June 30, 2027."], ["=", " End."]], old_at: [4, 1], new_at: [4, 2] },
];

const notesFor = (list: ViewNote[], canEdit = true): ViewNotes => ({
  list,
  canEdit,
  add: async () => ({}),
  remove: async () => {},
});

const note = (over: Partial<ViewNote>): ViewNote => ({
  id: "n1",
  versionId: "b",
  page: null,
  line: null,
  quote: null,
  body: "Client wants this.",
  authorName: "Alice",
  createdAt: "2026-11-27T12:00:00.000Z",
  canDelete: true,
  ...over,
});

const view = (notes: ViewNotes | null = null) =>
  renderToStaticMarkup(
    <DiffView from={{ id: "a", label: "Original Bill" }} to={{ id: "b", label: "Substitute Bill" }} hunks={hunks} wordsAdded={3} wordsRemoved={7} notes={notes} />,
  );

describe("folding unchanged words", () => {
  it("folds a long unchanged run inside a change to its ends, and keeps a short one whole", () => {
    const long = ` ${words(60)} `;
    const pieces = foldSegments([["+", "new"], ["=", long], ["-", "old"]]);
    const fold = pieces.find((p) => p.kind === "fold");
    expect(fold).toMatchObject({ kind: "fold", words: 60 - 2 * FOLD_KEEP });
    // Nothing is lost: the pieces put back together are the segments' text.
    expect(pieces.map((p) => p.text).join("")).toBe(`new${long}old`);
    expect(foldSegments([["=", words(10)], ["+", "x"]]).some((p) => p.kind === "fold")).toBe(false);
  });

  it("keeps only the end of a leading run and only the start of a trailing one", () => {
    const pieces = foldSegments([["=", words(50, "a")], ["+", "x"], ["=", words(50, "b")]]);
    expect(pieces.map((p) => p.kind)).toEqual(["fold", "text", "text", "text", "fold"]);
    expect(pieces[0]).toMatchObject({ words: 50 - FOLD_KEEP });
    expect(pieces[4]).toMatchObject({ words: 50 - FOLD_KEEP });
  });
});

describe("note places", () => {
  it("puts a note on the later version's added words, or the earlier one's removed words", () => {
    expect(notePlace(hunks[0]!, "a", "b")).toEqual({ versionId: "b", at: [2, 31], quote: "adopt" });
    expect(notePlace(hunks[2]!, "a", "b")).toEqual({ versionId: "a", at: [4, 1], quote: "This act expires June 30, 2027." });
    expect(changedWords(hunks[1]!, "new")).toBe("ninety days");
  });

  it("matches a note to its change by printed line, or by its words without one", () => {
    const keys = hunks.map((h) => hunkKeys(h, "a", "b"));
    expect(keys[0]).toContain(placeKey({ versionId: "b", page: 2, line: 31, quote: null }));
    expect(keys[1]).toContain(placeKey({ versionId: "b", quote: "ninety days" }));
  });

  it("steps between changes without wrapping", () => {
    expect(stepChange(3, -1, 1)).toBe(0);
    expect(stepChange(3, -1, -1)).toBe(2);
    expect(stepChange(3, 2, 1)).toBe(2);
    expect(stepChange(3, 0, -1)).toBe(0);
    expect(stepChange(0, -1, 1)).toBe(-1);
  });
});

describe("the comparison view", () => {
  it("has a toolbar with the counts, both layouts, the counter, and Previous and Next change", () => {
    const html = view();
    expect(html).toContain('role="toolbar" aria-label="Comparison controls"');
    expect(html).toContain("3 words added and 7 words removed, in 3 places.");
    expect(html).toContain('aria-label="Comparison layout"');
    expect(html).toContain('<button type="button" aria-pressed="true">Side by side</button>');
    expect(html).toContain('<button type="button" aria-pressed="false">Inline</button>');
    expect(html).toContain("Change 1 of 3");
    expect(html).toContain("Previous change");
    expect(html).toContain("Next change");
    expect(html).toContain("<kbd>J</kbd> next, <kbd>K</kbd> previous");
  });

  it("names each change's printed page and line in both versions, or says there are none", () => {
    const html = view();
    expect(html).toContain('id="change-1" tabindex="-1"');
    expect(html).toContain("Change 1:</span> Original Bill (page 2, line 30) to Substitute Bill (page 2, line 31)");
    expect(html).toContain("Change 2:</span> Original Bill (no line numbers) to Substitute Bill (no line numbers)");
    expect(html).toContain('data-label="Original Bill"');
    expect(html).toContain("<del>consider</del>");
    expect(html).toContain("<ins>adopt</ins>");
  });

  it("shows a fold button for a long unchanged run", () => {
    const long: Hunk[] = [{ segments: [["+", "x"], ["=", ` ${words(60)} `], ["-", "y"]], old_at: null, new_at: null }];
    const html = renderToStaticMarkup(<DiffView from={{ id: "a", label: "A" }} to={{ id: "b", label: "B" }} hunks={long} wordsAdded={1} wordsRemoved={1} />);
    expect(html).toContain(`aria-expanded="false">Show ${60 - 2 * FOLD_KEEP} unchanged words</button>`);
  });

  it("shows no note controls without notes (the public page)", () => {
    const html = view();
    expect(html).not.toContain("Add note");
    expect(html).not.toContain("hunk-notes");
  });

  it("shows a workspace note on its change, and one at another place under its own heading", () => {
    const html = view(
      notesFor([
        note({ id: "n1", page: 2, line: 31, quote: "adopt", body: "Client wants this." }),
        note({ id: "n2", quote: "ninety days", body: "Check the fiscal note." }),
        note({ id: "n3", versionId: "a", page: 9, line: 4, body: "Old section." }),
        note({ id: "n4", versionId: "zzz", page: 2, line: 31, body: "Another pair." }),
      ]),
    );
    const change1 = html.slice(html.indexOf('id="change-1"'), html.indexOf('id="change-2"'));
    expect(change1).toContain("Client wants this.");
    expect(change1).toContain("Alice, Nov 27, 2026");
    expect(change1).toContain("Delete note");
    expect(change1).toContain("Add note");
    const change2 = html.slice(html.indexOf('id="change-2"'), html.indexOf('id="change-3"'));
    expect(change2).toContain("Check the fiscal note.");
    expect(html).toContain("Notes elsewhere in these versions");
    expect(html).toContain("Original Bill, page 9, line 4");
    expect(html).not.toContain("Another pair.");
  });

  it("gives a viewer notes to read and no Add note or Delete note", () => {
    const html = view(notesFor([note({ page: 2, line: 31, canDelete: false })], false));
    expect(html).toContain("Client wants this.");
    expect(html).not.toContain("Add note");
    expect(html).not.toContain("Delete note");
  });

  it("never colors added or removed words with party red or blue, navy, or amber", () => {
    const css = siteCss();
    const rules = css.slice(css.indexOf("/* K-194, decision 0282"), css.indexOf("/* K-84, decision 0099: the text page"));
    expect(rules.length).toBeGreaterThan(100);
    for (const token of ["--dem", "--rep", "--navy", "--amber", "--pos-"]) {
      expect(rules.replace(/outline: 2px solid var\(--navy\)/g, "")).not.toContain(token);
    }
  });
});

// The worker's stored comparisons of HB 1128 (2025-26): Original, Substitute, Second Substitute.
type Stored = { from: string; to: string; hunks: Hunk[] };
const stored: Stored[] = (
  JSON.parse(
    readFileSync(join(__dirname, "..", "..", "..", "services/ingest/tests/fixtures/wa_text/2025-26/1128/diffs.json"), "utf8"),
  ) as { diffs: Stored[] }
).diffs;
const pairOf = (from: string, to: string) => stored.find((d) => d.from === from && d.to === to)!.hunks;

describe("review fixes on stored comparisons", () => {
  it("shows a note made on one pair at the same words when another pair starts that change earlier", () => {
    const sub = pairOf("1128-S", "1128-S2");
    const h = sub.find((x) => x.new_at?.[0] === 4 && x.new_at?.[1] === 16)!;
    const place = notePlace(h, "1128-S", "1128-S2");
    const saved = note({ versionId: place.versionId, page: place.at![0], line: place.at![1], quote: place.quote });
    // Original to Second Substitute groups an earlier edit (line 15) into the same change.
    const orig = pairOf("1128", "1128-S2");
    const { byChange, elsewhere } = matchNotes(orig, "1128", "1128-S2", [saved]);
    expect(elsewhere).toEqual([]);
    const at = byChange.findIndex((l) => l.length > 0);
    expect(orig[at]!.new_at).toEqual([4, 15]);
  });

  it("folds a long unchanged run inside a stored change", () => {
    const longest = Math.max(
      ...stored.flatMap((d) => d.hunks.flatMap((x) => x.segments.slice(1, -1).filter(([o]) => o === "=").map(([, t]) => t.split(/\s+/).filter(Boolean).length))),
    );
    expect(longest).toBeGreaterThanOrEqual(FOLD_MIN);
    expect(stored.some((d) => d.hunks.some((x) => foldSegments(x.segments).some((p) => p.kind === "fold")))).toBe(true);
  });

  it("cuts a long quote without a trailing space, as the server saves it", () => {
    const q = quoteOf(`${"a".repeat(QUOTE_LIMIT - 1)} next words`)!;
    expect(q).toBe(q.trim());
    expect(q.length).toBeLessThanOrEqual(QUOTE_LIMIT);
  });

  it("lists the notes on two versions with the same text", () => {
    const versions = [v("a", "Substitute Bill"), v("b", "Enrolled")];
    const same: Diff = { fromId: "a", toId: "b", wordsAdded: 0, wordsRemoved: 0, hunks: [], createdAt: new Date() };
    const notes = notesFor([note({ versionId: "a", page: 2, line: 3, body: "Kept note." })]);
    const html = renderToStaticMarkup(
      <VersionDiff href="/t" versions={versions} pair={[versions[0]!, versions[1]!]} diff={same} summaries={[]} queued={false} notes={notes} />,
    );
    expect(html).toContain("Enrolled has the same text as Substitute Bill.");
    expect(html).toContain("Kept note.");
    expect(html).toContain("Substitute Bill, page 2, line 3");
    const pub = renderToStaticMarkup(
      <VersionDiff href="/t" versions={versions} pair={[versions[0]!, versions[1]!]} diff={same} summaries={[]} queued={false} />,
    );
    expect(pub).not.toContain("Notes elsewhere");
    expect(renderToStaticMarkup(<NotesElsewhere notes={notes} list={[]} from={{ id: "a", label: "A" }} to={{ id: "b", label: "B" }} />)).toBe("");
  });
});

describe("picking two versions", () => {
  const versions = [
    v("a", "Original Bill", { versionDate: "2026-01-10" }),
    v("b", "Substitute Bill", { versionDate: "2026-02-03" }),
    v("c", "Engrossed Substitute", { versionDate: "2026-03-01", fromScan: true }),
    v("d", "Passed Legislature", { versionDate: "2026-03-12", hasText: false }),
    v("e", "Enrolled", { versionDate: "2026-03-20" }),
  ];
  const diff: Diff = { fromId: "a", toId: "e", wordsAdded: 3, wordsRemoved: 7, hunks, createdAt: new Date("2026-11-27T12:00:00Z") };

  it("names each version with its date, and marks a scan as never compared", () => {
    expect(pickLabel(versions[1]!)).toBe("Substitute Bill, Feb 3, 2026");
    expect(pickLabel(versions[2]!)).toBe("Engrossed Substitute, Mar 1, 2026 (scanned, cannot compare)");
  });

  it("offers any two versions with text in From and To, and names versions with no text yet", () => {
    const html = renderToStaticMarkup(
      <VersionDiff href="/t" versions={versions} pair={[versions[0]!, versions[4]!]} diff={diff} summaries={[]} queued={false} ask />,
    );
    expect(html).toContain("Original Bill, Jan 10, 2026");
    expect(html).toContain("Enrolled, Mar 20, 2026");
    expect(html).toContain("Text not fetched yet; read the official text for");
    expect(html).toContain('<a href="https://example.test/d.pdf">Passed Legislature</a>');
    expect(html).toContain('<span class="diff-step">Original Bill to Enrolled</span>');
    expect(html).toContain('id="change-3"');
  });

  it("waits for a pair with no stored diff with both official texts linked", () => {
    const html = renderToStaticMarkup(<DiffFetch from={versions[0]!} to={versions[4]!} />);
    expect(html).toContain('role="status"');
    expect(html).toContain("Until then, read the official texts:");
    expect(html).toContain('<a href="https://example.test/a.pdf">Original Bill</a>');
    expect(html).toContain('<a href="https://example.test/e.pdf">Enrolled</a>');
  });
});
