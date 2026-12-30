// K-846: an action card's Confirm failed with Next's "Server Action … was not found on the server"
// on a page opened before a deploy. Confirm and Undo now go through a route whose address stays.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { confirmProposalItem, undoConfirmedItem } from "@/lib/assistant/client/proposalConfirm";
import { proposalItemOf } from "@/lib/assistant/proposalItem";
import { PROPOSAL_COPY } from "@/lib/assistant/client/proposal-copy";

const item = { kind: "add_to_list", label: "Add HB 1960 to Test", args: { slug: "click", listId: "l1", billId: "b1", back: "" } };

function fakeFetch(status: number, body: unknown) {
  const sent: { url: string; body: unknown }[] = [];
  const f = (async (url: RequestInfo | URL, init?: RequestInit) => {
    sent.push({ url: String(url), body: JSON.parse(String(init?.body)) });
    return Response.json(body, { status });
  }) as typeof fetch;
  return Object.assign(f, { sent });
}

describe("the card's Confirm and Undo", () => {
  it("posts the row to the proposal route and returns the action's own words", async () => {
    const f = fakeFetch(200, { ok: true, message: "Added to Test.", undo: true });
    expect(await confirmProposalItem(item, f)).toEqual({ ok: true, message: "Added to Test.", undo: true });
    expect(f.sent[0]).toEqual({ url: "/api/assistant/proposal", body: { op: "run", item } });
    await undoConfirmedItem(item, f);
    expect(f.sent[1]!.body).toEqual({ op: "undo", item });
  });

  it("says it could not run on a failed call, and keeps only a same-site navigation", async () => {
    expect(await confirmProposalItem(item, fakeFetch(500, {}))).toEqual({ ok: false, message: PROPOSAL_COPY.failed });
    expect(await confirmProposalItem(item, fakeFetch(200, { ok: true, message: "Draft started", navigate: "//evil.test/x" })))
      .toEqual({ ok: true, message: "Draft started" });
    expect(await confirmProposalItem(item, fakeFetch(200, { ok: true, message: "Draft started", navigate: "/w/click/drafts/1" })))
      .toMatchObject({ navigate: "/w/click/drafts/1" });
  });

  it("no longer calls a server action from the drawer", () => {
    const drawer = readFileSync("components/assistant/Drawer.tsx", "utf8");
    expect(drawer).toContain("confirmProposalItem");
    expect(drawer).not.toMatch(/from "@\/lib\/assistant\/client\/proposalActions"/);
  });
});

describe("the route's row check", () => {
  it("takes a card row and refuses anything else", () => {
    expect(proposalItemOf(item)).toEqual(item);
    expect(proposalItemOf({ ...item, kind: "delete_everything" })).toBeNull();
    expect(proposalItemOf({ ...item, args: [] })).toBeNull();
    expect(proposalItemOf({ ...item, args: { big: "x".repeat(70_000) } })).toBeNull();
    expect(proposalItemOf("add_to_list")).toBeNull();
  });
});
