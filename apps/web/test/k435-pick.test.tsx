// K-435 (decision 0493): Track this bill, Add to list, and Follow (PickButton) change at once. The
// check flips before the server answers, the toast shows the action's words, and a refusal flips
// it back and shows the refusal. The page address never changes: the button only calls its action,
// which revalidates the workspace layout so the folder tree counts follow (lib/actions/track.ts).
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { elements, harness, render, settle, text as words } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const { PickButton } = await import("@/components/PickButton");
const { Toast } = await import("@/components/Toast");
type Props = Parameters<typeof PickButton>[0];
type PickResult = Awaited<ReturnType<Props["onToggle"]>>;

beforeEach(() => harness.reset());

function props(onToggle: Props["onToggle"]): Props {
  return {
    idle: "Track this bill",
    active: "Tracking",
    stop: "Stop tracking",
    what: "HB 1427",
    groups: [{ heading: "Acme", items: [{ key: "ws:acme", label: "All tracked bills", checked: false }] }],
    onToggle,
  };
}

function button(p: Props): ReactElement<Record<string, unknown>> {
  return elements(render(PickButton, p)).find((e) => e.type === "button")!;
}

/** What the button says: both words are in it, so its width never changes. */
const said = (p: Props) => button(p).props["aria-label"];

function toast(p: Props): string | undefined {
  const t = elements(render(PickButton, p)).find((e) => e.type === Toast);
  return t?.props.message as string | undefined;
}

describe("PickButton updates in place", () => {
  it("tracks at once, keeps the check after the server agrees, and shows the toast", async () => {
    let answer!: (r: PickResult) => void;
    const p = props(() => new Promise<PickResult>((r) => (answer = r)));
    (button(p).props.onClick as () => void)();
    // Before the server answers, the button already reads Tracking.
    expect(said(p)).toBe("Tracking: HB 1427");
    answer({ ok: true, message: "Tracking HB 1427", key: "list:1" });
    await settle();
    expect(said(p)).toBe("Tracking: HB 1427");
    expect(toast(p)).toBe("Tracking HB 1427");
  });

  it("a refusal puts the check back and shows its words", async () => {
    const p = props(async () => ({ ok: false, message: "Viewers cannot change lists." }));
    (button(p).props.onClick as () => void)();
    expect(said(p)).toBe("Tracking: HB 1427");
    await settle();
    expect(said(p)).toBe("Track this bill: HB 1427");
    expect(toast(p)).toBe("Viewers cannot change lists.");
  });

  it("a failed request counts as a refusal", async () => {
    const p = props(() => Promise.reject(new TypeError("fetch failed")));
    (button(p).props.onClick as () => void)();
    await settle();
    expect(said(p)).toBe("Track this bill: HB 1427");
    expect(toast(p)).toBe("Something went wrong. Try again.");
  });

  it("the next click after a made list undoes it by its new key", async () => {
    const seen: string[] = [];
    const p = props(async (key, checked) => (seen.push(`${key}:${checked}`), { ok: true, message: "ok", key: checked ? "list:1" : undefined }));
    (button(p).props.onClick as () => void)();
    await settle();
    // On, a press opens the menu and changes nothing: a second click never undoes the first (K-1225).
    (button(p).props.onClick as () => void)();
    expect(seen).toEqual(["ws:acme:true"]);
    const stop = elements(render(PickButton, p)).find((e) => e.props.role === "menuitem" && words(e) === "Stop tracking")!;
    (stop.props.onClick as () => void)();
    await settle();
    expect(seen).toEqual(["ws:acme:true", "list:1:false"]);
    expect(said(p)).toBe("Track this bill: HB 1427");
  });
});
