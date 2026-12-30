// K-930 (decision 0831): the search dialog's script loads after the first view. It opens as soon as
// the script is here, at once when it was fetched ahead, and a script that cannot load (a deploy in
// between) sends the reader to the bill list instead of doing nothing.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ states: [] as unknown[], at: 0, effects: [] as (() => void | (() => void))[] }));
vi.mock("react", async (original) => {
  const react = await original<typeof import("react")>();
  return {
    ...react,
    useState: (init: unknown) => {
      const i = h.at++;
      if (h.states.length <= i) h.states.push(typeof init === "function" ? (init as () => unknown)() : init);
      return [h.states[i], (next: unknown) => (h.states[i] = typeof next === "function" ? (next as (v: unknown) => unknown)(h.states[i]) : next)];
    },
    useRef: (value: unknown) => ({ current: value }),
    useEffect: (fn: () => void | (() => void)) => void h.effects.push(fn),
  };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/" }));

const Dialog = () => null;
const go = vi.hoisted(() => vi.fn());
vi.mock("@/lib/softNav", () => ({ useSoftNav: () => go }));
const onClose = vi.fn();
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

/** One render: what is drawn, after its effects run. */
function draw(LazySearch: (p: { workspace: null; onClose: () => void }) => unknown) {
  h.at = 0;
  h.effects = [];
  const drawn = LazySearch({ workspace: null, onClose }) as { type?: unknown } | null;
  const cleanups = h.effects.map((run) => run());
  return { type: drawn?.type ?? null, leave: () => cleanups.forEach((c) => c?.()) };
}

beforeEach(() => {
  vi.resetModules();
  h.states = [];
});
afterEach(() => {
  vi.doUnmock("@/components/SearchDialog");
  vi.clearAllMocks();
});

describe("LazySearch", () => {
  it("draws nothing until the script is here, then the dialog; the next open draws it at once", async () => {
    vi.doMock("@/components/SearchDialog", () => ({ SearchDialog: Dialog }));
    const { LazySearch } = await import("@/components/Keyboard");
    expect(draw(LazySearch).type).toBeNull();
    await settle();
    expect(draw(LazySearch).type).toBe(Dialog);
    h.states = [];
    expect(draw(LazySearch).type).toBe(Dialog);
    expect(go).not.toHaveBeenCalled();
  });

  it("goes to the bill list when the script cannot load, and nowhere when search was closed first", async () => {
    vi.doMock("@/components/SearchDialog", () => {
      throw new Error("404");
    });
    const { LazySearch } = await import("@/components/Keyboard");
    draw(LazySearch);
    await settle();
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(go).toHaveBeenCalledWith("/bills");
    vi.clearAllMocks();
    h.states = [];
    draw(LazySearch).leave();
    await settle();
    expect(go).not.toHaveBeenCalled();
  });
});
