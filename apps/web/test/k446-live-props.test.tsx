// K-446: the position menu and Track this bill take a new value from the page. A live refresh
// (K-438, decision 0496) re-renders a list with another member's change; before K-446 both
// controls kept the value they first rendered with, so the other tab still showed the old one
// (seen in production 2026-12-04: H.R. 185 set to Concerns in one tab stayed Oppose in the other).
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement, ReactNode } from "react";
import { elements, harness, render, settle, text as words } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const { PositionSelect } = await import("@/components/PositionSelect");
const { PickButton } = await import("@/components/PickButton");
type PosProps = Parameters<typeof PositionSelect>[0];
type PickProps = Parameters<typeof PickButton>[0];

beforeEach(() => harness.reset());

/** React re-runs a render that set state before it shows anything; the harness does not, so render twice. */
function settled<P>(component: (props: P) => ReactNode, props: P): ReactNode {
  render(component, props);
  return render(component, props);
}

function posButton(p: PosProps): ReactElement<Record<string, unknown>> {
  return elements(settled(PositionSelect, p)).find((e) => e.type === "button")!;
}

describe("PositionSelect follows the page", () => {
  const base: PosProps = { value: "oppose", stamp: null, label: "Position on H.R. 185", onChange: async () => ({ ok: true }) };

  it("shows a new value the page brings", () => {
    expect(posButton(base).props["aria-label"]).toBe("Position on H.R. 185: Oppose");
    expect(posButton({ ...base, value: "concerns" }).props["aria-label"]).toBe("Position on H.R. 185: Concerns");
  });

  it("keeps this tab's own choice while the page still sends the old value", async () => {
    posButton(base);
    (posButton(base).props.onClick as () => void)();
    const option = elements(render(PositionSelect, base)).find((e) => e.props.role === "option" && words(e).startsWith("Support"))!;
    (option.props.onClick as () => void)();
    await settle();
    expect(posButton(base).props["aria-label"]).toBe("Position on H.R. 185: Support");
    // The page re-reads with the saved value: it agrees, and nothing flips back.
    expect(posButton({ ...base, value: "support" }).props["aria-label"]).toBe("Position on H.R. 185: Support");
  });
});

describe("PickButton follows the page", () => {
  const groups = (checked: boolean): PickProps["groups"] => [
    { heading: "Acme", items: [{ key: "ws:acme", label: "All tracked bills", checked }] },
  ];
  const props = (checked: boolean): PickProps => ({
    idle: "Track this bill",
    active: "Tracking",
    stop: "Stop tracking",
    what: "HB 1427",
    groups: groups(checked),
    onToggle: async () => ({ ok: true, message: "ok" }),
  });
  const button = (p: PickProps) => elements(settled(PickButton, p)).find((e) => e.type === "button")!;
  /** Both words are in the button, so its width never changes; its name says which one shows. */
  const said = (checked: boolean) => button(props(checked)).props["aria-label"];

  it("shows another member's track after a refresh", () => {
    expect(said(false)).toBe("Track this bill: HB 1427");
    expect(said(true)).toBe("Tracking: HB 1427");
  });

  it("a new array with the same checks keeps this tab's own change", async () => {
    (button(props(false)).props.onClick as () => void)();
    await settle();
    expect(said(false)).toBe("Tracking: HB 1427");
  });
});
