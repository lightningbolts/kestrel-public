// K-739: one card for a batch, in checklist order, checked by default. Confirm runs only the
// checked rows, reports each row's own result, cannot run twice, and offers the app's Undo where
// it exists. The repo has no DOM library, so this uses the K-435 hook harness.
import type { ReactElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { elements, harness, render, text } from "./k435-hooks";
import { PROPOSAL_COPY } from "@/lib/assistant/client/proposal-copy";
import type { ProposalResult } from "@/lib/assistant/client/proposalActions";
import type { ProposalItemView, ProposalView } from "@/lib/assistant/client/turn";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const { ActionCard } = await import("@/components/assistant/ActionCard");

const item = (label: string): ProposalItemView => ({ kind: "add_to_list", label, args: { slug: "acme", listId: "l1", billId: label } });

const card: ProposalView = {
  id: "card-1",
  workspace: { id: "ws-1", name: "Acme" },
  items: [item("HB 1"), item("HB 2"), item("HB 3")],
};

function tree(props: Parameters<typeof ActionCard>[0]): ReactElement<Record<string, unknown>>[] {
  return elements(render(ActionCard, props));
}

function byText(nodes: ReactElement<Record<string, unknown>>[], tag: string, words: string) {
  return nodes.find((node) => node.type === tag && text(node).includes(words));
}

async function flush(): Promise<void> {
  for (let i = 0; i < 20; i += 1) await Promise.resolve();
}

describe("an action card", () => {
  it("shows the workspace and one checked row per action", () => {
    const nodes = tree({ card, onRun: async () => ({ ok: true, message: "Done" }), onUndo: async () => ({ ok: true, message: "Undone" }), onDismiss: () => undefined });
    expect(text(nodes[0]!)).toContain("Acme");
    const inputs = nodes.filter((node) => node.type === "input");
    expect(inputs).toHaveLength(3);
    expect(inputs.every((input) => input.props.checked === true)).toBe(true);
    expect(byText(nodes, "button", PROPOSAL_COPY.confirm)).toBeTruthy();
    expect(byText(nodes, "button", PROPOSAL_COPY.not_now)).toBeTruthy();
  });

  it("runs only the checked rows, in order, and reports each result", async () => {
    harness.reset();
    const calls: string[] = [];
    const onRun = vi.fn(async (row: ProposalItemView): Promise<ProposalResult> => {
      calls.push(row.label);
      return { ok: true, message: `Added ${row.label}`, undo: true };
    });
    const onUndo = vi.fn(async (): Promise<ProposalResult> => ({ ok: true, message: "Stopped tracking" }));
    let nodes = tree({ card, onRun, onUndo, onDismiss: () => undefined });

    const inputs = nodes.filter((node) => node.type === "input");
    (inputs[1]!.props.onChange as (event: { currentTarget: { checked: boolean } }) => void)({ currentTarget: { checked: false } });
    nodes = tree({ card, onRun, onUndo, onDismiss: () => undefined });

    (byText(nodes, "button", PROPOSAL_COPY.confirm)!.props.onClick as () => void)();
    await flush();
    nodes = tree({ card, onRun, onUndo, onDismiss: () => undefined });

    expect(calls).toEqual(["HB 1", "HB 3"]);
    expect(text(nodes[0]!)).toContain("Added HB 1");
    expect(text(nodes[0]!)).toContain(PROPOSAL_COPY.skipped);
    expect(text(nodes[0]!)).toContain("Added HB 3");
    // The checkboxes and Confirm stay shut after the run; a second click runs nothing.
    expect((byText(nodes, "button", PROPOSAL_COPY.done)!.props.disabled as boolean)).toBe(true);
    (byText(nodes, "button", PROPOSAL_COPY.done)!.props.onClick as () => void)();
    await flush();
    expect(calls).toEqual(["HB 1", "HB 3"]);
    expect(onRun).toHaveBeenCalledTimes(2);
  });

  it("offers Undo on a done row and calls it once", async () => {
    harness.reset();
    const onRun = vi.fn(async (): Promise<ProposalResult> => ({ ok: true, message: "Tracking HB 1", undo: true }));
    const onUndo = vi.fn(async (): Promise<ProposalResult> => ({ ok: true, message: "Stopped tracking HB 1" }));
    let nodes = tree({ card: { ...card, items: [item("HB 1")] }, onRun, onUndo, onDismiss: () => undefined });
    (byText(nodes, "button", PROPOSAL_COPY.confirm)!.props.onClick as () => void)();
    await flush();
    nodes = tree({ card: { ...card, items: [item("HB 1")] }, onRun, onUndo, onDismiss: () => undefined });

    const undo = byText(nodes, "button", PROPOSAL_COPY.undo);
    expect(undo).toBeTruthy();
    (undo!.props.onClick as () => void)();
    await flush();
    nodes = tree({ card: { ...card, items: [item("HB 1")] }, onRun, onUndo, onDismiss: () => undefined });
    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(text(nodes[0]!)).toContain("Stopped tracking HB 1");
    expect(text(nodes[0]!)).toContain(PROPOSAL_COPY.undone);
    expect(byText(nodes, "button", PROPOSAL_COPY.undo)).toBeUndefined();
  });

  it("Not now runs nothing and dismisses the card", () => {
    harness.reset();
    const onRun = vi.fn(async (): Promise<ProposalResult> => ({ ok: true, message: "Done" }));
    const onDismiss = vi.fn();
    const nodes = tree({ card, onRun, onUndo: async () => ({ ok: true, message: "Undone" }), onDismiss });
    (byText(nodes, "button", PROPOSAL_COPY.not_now)!.props.onClick as () => void)();
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(onRun).not.toHaveBeenCalled();
  });
});
