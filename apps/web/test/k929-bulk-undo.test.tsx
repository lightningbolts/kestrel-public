// K-929 fix round (decision 0829): a bulk removal shows the Undo button.
// Both bulk forms (the bar's scripted confirm and the no-script confirm step, once scripts load)
// are ActionForms, so the toast comes from ActionForm's own path (toastWithUndo), not a separate
// toast call. The test runs each form's action as React does and reads the toast the reader sees.
// The action here answers as bulkListAction does for a confirmed removal (k929-undo.test.ts runs
// the real action against the database and checks its answer).
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { elements, harness, render, transition } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));
const { undoRemovalAction } = vi.hoisted(() => ({ undoRemovalAction: vi.fn() }));
vi.mock("@/lib/actions/workspace", () => ({ undoRemovalAction }));

const { ActionForm } = await import("@/components/ActionForm");
const { BulkBar, BulkRemoveConfirm } = await import("@/components/BulkBar");
const { toastNow } = await import("@/components/Toast");
const { removedLine } = await import("@/lib/removal");
const { settled } = await import("@/lib/inPlace");

const TOKEN = "0190a4b2-0000-7000-8000-00000000000b";
const removed = vi.fn(async () => settled({ done: removedLine(3), undo: { slug: "acme", token: TOKEN } }));

beforeEach(() => {
  harness.reset();
  harness.contexts.set(AppRouterContext, { push: () => undefined, replace: () => undefined, refresh: () => undefined });
  // The bar clears its ticked rows once settled; there are none here.
  vi.stubGlobal("document", { querySelectorAll: () => [], querySelector: () => null });
  vi.stubGlobal("CSS", { escape: (s: string) => s });
  removed.mockClear();
  undoRemovalAction.mockReset();
});

/** Runs the bulk form's action the way React does after hydration, and returns the toast shown. */
async function removeThrough(component: (p: never) => never, props: object) {
  const form = elements(render(component as never, props as never)).find((e) => e.type === ActionForm)!;
  const shown = elements(render(ActionForm, form.props as never)).find((e) => e.type === "form")!;
  const data = new FormData();
  data.set("op", "remove-confirmed");
  data.append("itemId", "i1");
  await transition(async () => {
    await (shown.props.action as (f: FormData) => Promise<void>)(data);
  });
  return toastNow()!;
}

describe("a bulk removal", () => {
  it("offers Undo from the bar's form, with the removal's token", async () => {
    const toast = await removeThrough(BulkBar as never, {
      form: "bulk",
      action: removed,
      ask: async () => ({}),
      owners: [],
      grades: [],
      holders: null,
      lists: [],
    });
    expect(removed).toHaveBeenCalledTimes(1);
    expect(toast.text).toBe("Removed 3 bills from the list.");
    expect(toast.action?.label).toBe("Undo");
    undoRemovalAction.mockResolvedValue({ ok: true, message: "Restored 3 bills." });
    await toast.action!.onAction();
    expect(undoRemovalAction).toHaveBeenCalledWith("acme", TOKEN);
  });

  it("offers Undo from the confirm step's form too", async () => {
    const toast = await removeThrough(BulkRemoveConfirm as never, {
      action: removed,
      items: [{ itemId: "i1", identifier: "HB 101" }],
      line: null,
      positions: 0,
      cancelHref: "/w/acme/lists/l1",
    });
    expect(toast.text).toBe("Removed 3 bills from the list.");
    expect(toast.action?.label).toBe("Undo");
  });
});
