// K-740: a report card says where the file will arrive, and a draft opens only after every row
// has run. When another row follows the draft, the row shows a link instead of leaving the page.
// The repo has no DOM library, so this uses the K-435 hook harness, as the K-739 card test does.
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { elements, harness, render, text } from "./k435-hooks";
import { PROPOSAL_COPY } from "@/lib/assistant/client/proposal-copy";
import type { ProposalResult } from "@/lib/assistant/client/proposalActions";
import type { ProposalItemView, ProposalView } from "@/lib/assistant/client/turn";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const { ActionCard } = await import("@/components/assistant/ActionCard");

const item = (kind: string, label: string): ProposalItemView => ({ kind, label, args: { slug: "acme" } });

function tree(props: Parameters<typeof ActionCard>[0]): ReactElement<Record<string, unknown>>[] {
  return elements(render(ActionCard, props));
}

function byText(nodes: ReactElement<Record<string, unknown>>[], tag: string, words: string) {
  return nodes.find((node) => node.type === tag && text(node).includes(words));
}

async function flush(): Promise<void> {
  for (let i = 0; i < 30; i += 1) await Promise.resolve();
}

function card(kinds: string[]): ProposalView {
  return {
    id: "card-1",
    workspace: { id: "ws-1", name: "Acme" },
    items: kinds.map((kind) => item(kind, `${kind} row`)),
  };
}

describe("a report card", () => {
  it("says the file arrives by email or on the Reports page", () => {
    const nodes = tree({
      card: card(["report"]),
      onRun: async () => ({ ok: true, message: "Queued" }),
      onUndo: async () => ({ ok: true, message: "Undone" }),
      onDismiss: () => undefined,
    });
    expect(text(nodes[0]!)).toContain(PROPOSAL_COPY.report_arrives);
  });
});

describe("a draft row", () => {
  it("opens only after every row has run", async () => {
    harness.reset();
    const calls: string[] = [];
    const onNavigate = vi.fn();
    const onRun = vi.fn(async (row: ProposalItemView): Promise<ProposalResult> => {
      calls.push(row.kind);
      return row.kind === "draft"
        ? { ok: true, message: "Draft started", navigate: "/w/acme/drafts/d1" }
        : { ok: true, message: "Added" };
    });
    let nodes = tree({
      card: card(["add_to_list", "draft"]),
      onRun,
      onUndo: async () => ({ ok: true, message: "Undone" }),
      onDismiss: () => undefined,
      onNavigate,
    });
    (byText(nodes, "button", PROPOSAL_COPY.confirm)!.props.onClick as () => void)();
    await flush();
    nodes = tree({
      card: card(["add_to_list", "draft"]),
      onRun,
      onUndo: async () => ({ ok: true, message: "Undone" }),
      onDismiss: () => undefined,
      onNavigate,
    });

    expect(calls).toEqual(["add_to_list", "draft"]);
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate).toHaveBeenCalledWith("/w/acme/drafts/d1");
    expect(nodes.some((node) => node.type === "a" && node.props.href === "/w/acme/drafts/d1")).toBe(false);
  });

  it("shows a link instead of navigating when another row follows", async () => {
    harness.reset();
    const onNavigate = vi.fn();
    const onRun = vi.fn(async (row: ProposalItemView): Promise<ProposalResult> =>
      row.kind === "draft"
        ? { ok: true, message: "Draft started", navigate: "/w/acme/drafts/d1" }
        : { ok: true, message: "Queued" },
    );
    let nodes = tree({
      card: card(["draft", "report"]),
      onRun,
      onUndo: async () => ({ ok: true, message: "Undone" }),
      onDismiss: () => undefined,
      onNavigate,
    });
    (byText(nodes, "button", PROPOSAL_COPY.confirm)!.props.onClick as () => void)();
    await flush();
    nodes = tree({
      card: card(["draft", "report"]),
      onRun,
      onUndo: async () => ({ ok: true, message: "Undone" }),
      onDismiss: () => undefined,
      onNavigate,
    });

    expect(onNavigate).not.toHaveBeenCalled();
    const link = nodes.find((node) => node.type === "a" && node.props.href === "/w/acme/drafts/d1");
    expect(link).toBeTruthy();
    expect(text(link!)).toContain(PROPOSAL_COPY.draft_open);
  });
});
