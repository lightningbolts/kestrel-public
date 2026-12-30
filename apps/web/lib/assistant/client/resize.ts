
export type Size = { width: number; height: number };
export type Bounds = Size & { top: number; right: number };
export type Edge = "left" | "bottom" | "corner";
/** The narrowest the dialog goes: about a phone column, so the page reads beside it (K-1027). */
export const MIN_WIDTH = 360;
/** Below this width the sidebar closes and opens as an overlay. */
export const NARROW_WIDTH = 600;
export function clampSize(size: Size, bounds: Bounds): Size {
  const width = Math.max(0, bounds.width - bounds.right - 24);
  const height = Math.max(0, bounds.height - bounds.top - 24);
  return { width: Math.min(width, Math.max(MIN_WIDTH, size.width)), height: Math.min(height, Math.max(420, size.height)) };
}
export function resizeSize(size: Size, edge: Edge, dx: number, dy: number, bounds: Bounds): Size {
  return clampSize({ width: size.width - (edge === "bottom" ? 0 : dx), height: size.height + (edge === "left" ? 0 : dy) }, bounds);
}
/** The docked dialog's first width beside the page (K-1027 review): a column, not a window. */
export const DOCK_WIDTH = 400;
/**
 * The saved size. Docked beside the page (above 768 px) the dialog has its own size, kept apart from
 * the 768 px dialog's: about 400 px wide and the window's height under the header, until the reader
 * widens it; then their size is kept for next time.
 */
export function sizeStorage(storage: Pick<Storage, "getItem" | "setItem">, docked = false) {
  const key = docked ? "kestrel.assistant.dock-size" : "kestrel.assistant.size";
  return {
    read(bounds: Bounds): Size {
      const fallback = docked
        ? { width: DOCK_WIDTH, height: bounds.height - bounds.top - 24 }
        : { width: Math.min(960, bounds.width * .94), height: Math.min(720, bounds.height * .86) };
      try { const size = JSON.parse(storage.getItem(key) ?? "null"); return clampSize(size && Number.isFinite(size.width) && Number.isFinite(size.height) ? size : fallback, bounds); }
      catch { return clampSize(fallback, bounds); }
    },
    save(size: Size) { try { storage.setItem(key, JSON.stringify(size)); } catch { /* Storage disabled. */ } },
  };
}
