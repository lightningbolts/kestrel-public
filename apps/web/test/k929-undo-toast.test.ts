// K-929 (decision 0829), part B: the words of a list removal and the Undo button of its toast.
// No database: the server action is replaced, and only what the browser sends is checked.
import { beforeEach, describe, expect, it, vi } from "vitest";

const { undoRemovalAction } = vi.hoisted(() => ({ undoRemovalAction: vi.fn() }));
vi.mock("@/lib/actions/workspace", () => ({ undoRemovalAction }));

import { toastWithUndo } from "@/components/ActionForm";
import { toastNow } from "@/components/Toast";
import { removedLine, restoredLine } from "@/lib/removal";
import { settled } from "@/lib/inPlace";

beforeEach(() => {
  undoRemovalAction.mockReset();
});

describe("the words", () => {
  it("names how many bills were removed, singular for one", () => {
    expect(removedLine(1)).toBe("Removed 1 bill from the list.");
    expect(removedLine(2)).toBe("Removed 2 bills from the list.");
    expect(removedLine(100)).toBe("Removed 100 bills from the list.");
  });

  it("says what an undo brought back", () => {
    expect(restoredLine(1, 0)).toBe("Restored 1 bill.");
    expect(restoredLine(3, 0)).toBe("Restored 3 bills.");
    expect(restoredLine(2, 1)).toBe("Restored 2 bills. 1 already back.");
    expect(restoredLine(0, 2)).toBe("Those bills are already back on the list.");
  });
});

describe("the toast of a removal", () => {
  it("offers Undo, which sends the workspace and the removal's token and nothing else", async () => {
    undoRemovalAction.mockResolvedValue({ ok: true, message: "Restored 2 bills." });
    toastWithUndo("Removed 2 bills from the list.", { slug: "acme", token: "0190a4b2-0000-7000-8000-00000000000a" });
    const shown = toastNow()!;
    expect(shown.text).toBe("Removed 2 bills from the list.");
    expect(shown.action?.label).toBe("Undo");
    await shown.action!.onAction();
    expect(undoRemovalAction).toHaveBeenCalledTimes(1);
    expect(undoRemovalAction).toHaveBeenCalledWith("acme", "0190a4b2-0000-7000-8000-00000000000a");
    expect(toastNow()!.text).toBe("Restored 2 bills.");
    expect(toastNow()!.action).toBeUndefined();
  });

  it("shows a refusal in a new toast, without a second Undo", async () => {
    undoRemovalAction.mockResolvedValue({ ok: false, message: "Undo is only available for 10 minutes after a removal." });
    toastWithUndo("Removed 1 bill from the list.", { slug: "acme", token: "t" });
    await toastNow()!.action!.onAction();
    expect(toastNow()).toMatchObject({ text: "Undo is only available for 10 minutes after a removal." });
    expect(toastNow()!.action).toBeUndefined();
  });

  it("stays for another try when the call itself fails", async () => {
    undoRemovalAction.mockImplementation(async () => {
      throw new Error("offline");
    });
    toastWithUndo("Removed 1 bill from the list.", { slug: "acme", token: "t" });
    const before = toastNow()!;
    await expect(before.action!.onAction()).rejects.toThrow("offline");
    expect(toastNow()).toBe(before);
  });

  it("is a plain toast when the action offers no undo", () => {
    toastWithUndo("Marked all as seen");
    expect(toastNow()!.text).toBe("Marked all as seen");
    expect(toastNow()!.action).toBeUndefined();
  });

  it("carries the undo from a settled removal and drops it from a refusal", () => {
    expect(settled({ done: "Removed 1 bill from the list.", undo: { slug: "acme", token: "t" } })).toEqual({
      ok: true,
      message: "Removed 1 bill from the list.",
      undo: { slug: "acme", token: "t" },
    });
    expect(settled({ done: "Marked all as seen" })).toEqual({ ok: true, message: "Marked all as seen" });
    expect(settled({ error: "Viewers cannot change lists." })).toEqual({ ok: false, message: "Viewers cannot change lists." });
  });
});
