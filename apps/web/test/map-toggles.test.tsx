// The map's borders and full-screen buttons name the action they take ("Show borders", "Exit full
// screen"), so they carry no pressed state: "Show borders, pressed" would read as borders shown
// (UI test 2026-11-25, D-06). "Drop a pin" keeps its label and its pressed state.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { KestrelMap } from "@/components/map/KestrelMap";
import { COPY } from "@/lib/map/copy";
import { initialState } from "@/lib/map/state";

describe("map tool buttons", () => {
  it("give the action as the label, with no pressed state", () => {
    const page = renderToStaticMarkup(<KestrelMap tilesUrl="https://tiles.example/" initial={initialState({})} states={[]} />);
    const button = (label: string) => page.match(new RegExp(`<button[^>]*>${label}</button>`))?.[0];
    expect(button(COPY.bordersOn)).toBeDefined();
    expect(button(COPY.bordersOn)).not.toContain("aria-pressed");
    expect(button(COPY.fullScreen)).toBeDefined();
    expect(button(COPY.fullScreen)).not.toContain("aria-pressed");
    expect(button(COPY.dropPin)).toContain('aria-pressed="false"');
  });
});
