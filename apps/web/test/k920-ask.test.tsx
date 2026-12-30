// K-920 (decision 0821): the Ask Kestrel buttons on a roll call and on a version comparison. Each
// opens the drawer with a question that names its records by ids that never change, runs no model,
// and pulls no assistant code into the page's first load.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AskAboutButton } from "@/components/assistant/AskAboutButton";
import { changesQuestion, VersionDiff } from "@/components/VersionDiff";
import { voteQuestions } from "@/components/VoteDetail";
import { ASK_EVENT } from "@/lib/assistant/open";
import type { Version, VersionDiff as Diff } from "@/lib/data/versions";

const WEB = join(__dirname, "..");
const VOTE = "11111111-1111-4111-8111-111111111111";
const BILL = "22222222-2222-4222-8222-222222222222";
const COMMITTEE = "33333333-3333-4333-8333-333333333333";
const FROM = "44444444-4444-4444-8444-444444444444";
const TO = "55555555-5555-4555-8555-555555555555";

const head = {
  id: VOTE,
  abbr: "wa",
  sessionName: "2025-2026 Regular Session",
  billId: BILL,
  billIdentifier: "HB 1427",
  committeeId: null,
  committeeName: null,
};
const version = (id: string, label: string, extra: Partial<Version> = {}): Version => ({
  id, label, note: null, versionDate: null, url: "https://example.gov/x.pdf", pageCount: 1, hasText: true, fromScan: false, ...extra,
});
const from = version(FROM, "Original Bill");
const to = version(TO, "Substitute");
const diff: Diff = {
  fromId: FROM, toId: TO, wordsAdded: 1, wordsRemoved: 0, createdAt: new Date("2026-01-05T00:00:00Z"),
  hunks: [{ segments: [["=", "a "], ["+", "b"]], old_at: [1, 1], new_at: [1, 1] }],
};

afterEach(() => vi.unstubAllGlobals());

describe("AskAboutButton", () => {
  it("takes a label and the small size, and keeps the bills page's button as it was", () => {
    expect(renderToStaticMarkup(<AskAboutButton small label="Ask about party breaks" question="q" />)).toBe(
      '<button type="button" class="btn small">Ask about party breaks</button>',
    );
    expect(renderToStaticMarkup(<AskAboutButton question="q" />)).toContain('class="btn ask-about">Ask Kestrel about this<');
  });

  it("only sends the open event with the question, for a new chat: no request, no model turn", () => {
    const dispatchEvent = vi.fn();
    const fetchSpy = vi.fn();
    vi.stubGlobal("window", { dispatchEvent });
    vi.stubGlobal("fetch", fetchSpy);
    (AskAboutButton({ question: "What changed?", small: true }).props.onClick as () => void)();
    expect(dispatchEvent).toHaveBeenCalledTimes(1);
    const event = dispatchEvent.mock.calls[0]![0] as CustomEvent;
    expect(event.type).toBe(ASK_EVENT);
    expect(event.detail).toEqual({ question: "What changed?", fresh: true });
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("imports only the copy and the open event, which import nothing", () => {
    const imports = (path: string) => [...readFileSync(join(WEB, path), "utf8").matchAll(/(?:from|import\()\s*"([^"]+)"/g)].map((m) => m[1]);
    expect(imports("components/assistant/AskAboutButton.tsx")).toEqual(["@/lib/assistant/header-copy", "@/lib/assistant/open"]);
    expect(imports("lib/assistant/header-copy.ts")).toEqual([]);
    expect(imports("lib/assistant/open.ts")).toEqual([]);
  });
});

describe("the roll call's questions", () => {
  it("name the state, session, bill, and vote by id", () => {
    const questions = voteQuestions(head, true, null);
    expect(questions.map((q) => q.label)).toEqual(["Ask about party breaks", "Ask about committee members"]);
    for (const { question } of questions) {
      expect(question).toContain(`Roll call: WA, 2025-2026 Regular Session, HB 1427, bill_id ${BILL}, vote_id ${VOTE}.`);
    }
  });

  it("ask about party breaks only when a member broke", () => {
    expect(voteQuestions(head, false, null).map((q) => q.label)).toEqual(["Ask about committee members"]);
  });

  it("name the highlighted committee, else the vote's own, and leave out a bill the vote does not have", () => {
    const own = { ...head, committeeId: "own-id", committeeName: "Rules" };
    expect(voteQuestions(own, false, { id: COMMITTEE, name: "Finance" })[0]!.question).toContain(`Finance committee (committee_id ${COMMITTEE})`);
    expect(voteQuestions(own, false, null)[0]!.question).toContain("Rules committee (committee_id own-id)");
    const bare = { ...head, billId: null, billIdentifier: null };
    expect(voteQuestions(bare, false, null)).toEqual([]);
    expect(voteQuestions(bare, true, null)[0]!.question).not.toMatch(/bill_id|null|undefined/);
  });
});

describe("the comparison's question", () => {
  it("names the bill from the public address and both versions by id", () => {
    const q = changesQuestion("/bills/wa/2025-2026/hb-1427/text", "wa", from, to);
    expect(q).toContain("from Original Bill to Substitute?");
    expect(q).toContain("Bill: WA, session 2025-2026, HB 1427.");
    expect(q).toContain(`From version_id ${FROM} to version_id ${TO}.`);
  });

  it("names the bill by id in a workspace, and never the workspace", () => {
    const q = changesQuestion(`/w/secret-firm/bills/${BILL}`, "wa", from, to);
    expect(q).toContain(`Bill: WA, bill_id ${BILL}.`);
    expect(q).not.toContain("secret-firm");
  });

  it("is offered only when there are changes to read", () => {
    const draw = (pair: [Version, Version] | null, d: Diff | null) =>
      renderToStaticMarkup(
        <VersionDiff href="/bills/wa/2025-2026/hb-1427/text" versions={[from, to]} pair={pair} diff={d} summaries={[]} abbr="wa" queued={false} />,
      );
    const label = "Ask about policy changes";
    expect(draw([from, to], diff)).toContain(`class="btn small">${label}<`);
    expect(draw([from, to], { ...diff, hunks: [] })).not.toContain(label);
    expect(draw([from, to], null)).not.toContain(label);
    expect(draw([from, version(TO, "Scan", { fromScan: true })], diff)).not.toContain(label);
    expect(draw(null, null)).not.toContain(label);
  });
});
