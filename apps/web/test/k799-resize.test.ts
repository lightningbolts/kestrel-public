import { describe, expect, it } from "vitest";
import { clampSize, resizeSize, sizeStorage } from "@/lib/assistant/client/resize";
describe("dialog resizing", () => {
  const viewport = { width: 1200, height: 900, top: 72, right: 24 };
  it("clamps all handles to the minimum and available viewport", () => {
    expect(clampSize({ width: 10, height: 10 }, viewport)).toEqual({ width: 360, height: 420 });
    expect(clampSize({ width: 9999, height: 9999 }, viewport)).toEqual({ width: 1152, height: 804 });
    expect(resizeSize({ width: 800, height: 600 }, "left", -24, 0, viewport).width).toBe(824);
    expect(resizeSize({ width: 800, height: 600 }, "bottom", 0, 24, viewport).height).toBe(624);
    expect(resizeSize({ width: 800, height: 600 }, "corner", -24, 24, viewport)).toEqual({ width: 824, height: 624 });
  });
  it("persists a size and clamps restored dimensions after a window shrinks", () => {
    const values = new Map<string, string>();
    const storage = { getItem: (key: string) => values.get(key) ?? null,
      setItem: (key: string, value: string) => { values.set(key, value); } };
    sizeStorage(storage).save({ width: 1000, height: 700 });
    expect(sizeStorage(storage).read({ ...viewport, width: 800, height: 600 })).toEqual({ width: 752, height: 504 });
  });
});
