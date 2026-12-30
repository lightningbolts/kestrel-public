// K-438 (decision 0496): a live refresh brings a teammate's saved draft text. A section this reader
// has not touched takes it; a section they are typing in keeps their draft (its next save meets the
// existing conflict words, "Someone else saved this section while you were editing."). The effect
// statement works the same way. Uses the K-435 hook harness (the repo has no DOM library).
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { elements, harness, render } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const { DraftEditor } = await import("@/components/DraftEditor");
type Props = Parameters<typeof DraftEditor>[0];

const S1 = "11111111-0000-4000-8000-000000000001";
const S2 = "11111111-0000-4000-8000-000000000002";

function props(edited: Record<string, string>, effect: string | null): Props {
  return {
    sections: [
      { id: S1, ordinal: 1, heading: "Sec. 1", body: "The cap is ten.", charStart: 0 },
      { id: S2, ordinal: 2, heading: "Sec. 2", body: "Takes effect in July.", charStart: 16 },
    ] as Props["sections"],
    lines: [],
    edited,
    effect,
    canEdit: true,
    save: async () => ({ ok: true, updatedAt: "2026-12-03T12:00:00Z" }),
    saveEffect: async () => ({ ok: true }),
  };
}

function field(tree: ReturnType<typeof render>, id: string): ReactElement<Record<string, unknown>> {
  return elements(tree).find((e) => e.props.id === id)!;
}

beforeEach(() => harness.reset());

describe("a draft open on two screens", () => {
  it("takes a teammate's text where the reader has not typed, and keeps what they are typing", () => {
    let tree = render(DraftEditor, props({}, "Raises the cap."));
    (field(tree, `sec-${S2}`).props.onChange as (e: { target: { value: string } }) => void)({
      target: { value: "Takes effect in Janu" },
    });
    tree = render(DraftEditor, props({}, "Raises the cap."));
    expect(field(tree, `sec-${S2}`).props.value).toBe("Takes effect in Janu");

    // The refresh after a teammate saved both sections and the effect. The editor updates its state
    // while rendering, and React renders again at once; the harness needs the second call.
    const after = props({ [S1]: "The cap is twelve.", [S2]: "Takes effect in August." }, "Raises the cap to twelve.");
    render(DraftEditor, after);
    tree = render(DraftEditor, after);
    expect(field(tree, `sec-${S1}`).props.value).toBe("The cap is twelve.");
    expect(field(tree, `sec-${S2}`).props.value).toBe("Takes effect in Janu");
    expect(field(tree, "effect").props.value).toBe("Raises the cap to twelve.");

    // And it stays that way on the next render.
    tree = render(DraftEditor, props({ [S1]: "The cap is twelve.", [S2]: "Takes effect in August." }, "Raises the cap to twelve."));
    expect(field(tree, `sec-${S1}`).props.value).toBe("The cap is twelve.");
    expect(field(tree, `sec-${S2}`).props.value).toBe("Takes effect in Janu");
  });

  it("keeps an effect statement the reader is typing", () => {
    let tree = render(DraftEditor, props({}, "Raises the cap."));
    (field(tree, "effect").props.onValueChange as (v: string) => void)("Raises the cap and");
    render(DraftEditor, props({}, "Lowers the cap."));
    tree = render(DraftEditor, props({}, "Lowers the cap."));
    expect(field(tree, "effect").props.value).toBe("Raises the cap and");
  });
});
