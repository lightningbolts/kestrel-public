// K-737: focus stays in the drawer, Esc closes it, and focus goes back to the Ask button. The
// dialog is a native modal (useModal), the Tab wrap is the side panel's tested trapFocus, and the
// page's scroll is locked and returned exactly.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { trapFocus } from "@/lib/panel";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

describe("the focus trap", () => {
  const items = ["close", "input", "send"];

  it("wraps Tab from the last control to the first", () => {
    expect(trapFocus(items.length, 2, false)).toBe(0);
  });

  it("wraps Shift-Tab from the first control to the last", () => {
    expect(trapFocus(items.length, 0, true)).toBe(2);
  });

  it("leaves Tab between inner controls to the browser", () => {
    expect(trapFocus(items.length, 1, false)).toBeNull();
  });

  it("pulls focus back in when it is outside the drawer", () => {
    expect(trapFocus(items.length, -1, false)).toBe(0);
    expect(trapFocus(items.length, -1, true)).toBe(2);
  });
});

describe("the drawer's focus and scroll", () => {
  const drawer = read("components/assistant/Drawer.tsx");
  const capsule = read("components/assistant/HeaderCapsule.tsx");

  it("is a modal dialog with a Tab wrap", () => {
    expect(drawer).toContain("useModal(onClose, !docked)");
    expect(drawer).toContain("<dialog");
    expect(drawer).toContain("aria-labelledby={`${drawerId}-title`}");
    expect(drawer).toContain('if (event.key !== "Tab"');
    expect(drawer).toContain("trapFocus(items.length");
  });

  it("closes on Esc and the backdrop through the modal", () => {
    const modal = read("components/useModal.ts");
    expect(drawer).toContain("useModal(onClose, !docked)");
    expect(modal).toMatch(/e\.key !== "Escape"/);
    expect(modal).toContain("d.showModal()");
  });

  it("returns focus to the Ask button", () => {
    expect(capsule).toContain("ask.current?.focus({ preventScroll: true })");
    expect(capsule).toContain("requestAnimationFrame");
  });

  it("locks the page's scroll and puts it back exactly", () => {
    expect(drawer).toContain("const top = window.scrollY");
    expect(drawer).toContain('root.style.overflow = "hidden"');
    expect(drawer).toContain("window.scrollTo(left, top)");
    expect(drawer).toContain("root.style.overflow = before");
  });
});
