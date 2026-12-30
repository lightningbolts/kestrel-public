"use client";
import { useRef, useState, type CSSProperties } from "react";
import { clampSize, MIN_WIDTH, resizeSize, sizeStorage, type Edge, type Size } from "@/lib/assistant/client/resize";
import { useIsoLayoutEffect } from "@/lib/assistant/client/anchor";
/**
 * The dialog's size and place. Docked (K-1027 review) it stands against the window's right edge,
 * 16 px in, under the header, on every page alike; the 768 px dialog hangs from the Ask button.
 */
export function useDialogSize(anchor: HTMLElement | null, enabled: boolean, docked = false) {
  const bounds = () => ({ width: window.innerWidth, height: window.innerHeight,
    top: Math.max(24, Math.min(anchor ? anchor.getBoundingClientRect().bottom + 8 : 72, window.innerHeight - 444)),
    right: docked ? 16 : Math.max(24, Math.min(window.innerWidth - MIN_WIDTH - 24, anchor ? window.innerWidth - anchor.getBoundingClientRect().right : 24)) });
  // K-827: the saved size is read for the first render, and kept in a layout effect, so a reload
  // does not paint the default size and then resize (a layout shift on every first open).
  const [size, setSize] = useState<Size | null>(() =>
    enabled && typeof window !== "undefined" ? sizeStorage(window.localStorage, docked).read(bounds()) : null);
  useIsoLayoutEffect(() => {
    if (!enabled) return;
    const fit = () => setSize((current) => current ? clampSize(current, bounds()) : sizeStorage(window.localStorage, docked).read(bounds()));
    fit();
    if (typeof window.addEventListener !== "function") return;
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
    // Recalculate when the button or desktop breakpoint changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anchor, enabled, docked]);
  const change = (initial: Size, edge: Edge, dx: number, dy: number) => {
    const next = resizeSize(initial, edge, dx, dy, bounds());
    setSize(next); sizeStorage(window.localStorage, docked).save(next);
  };
  const style: CSSProperties = enabled && size ? { width: size.width, height: size.height,
    top: bounds().top, right: bounds().right } : {};
  return { size, style, change };
}
export function ResizeHandles({ sizing }: { sizing: ReturnType<typeof useDialogSize> }) {
  const drag = useRef<{ x: number; y: number; size: Size } | null>(null);
  if (!sizing.size) return null;
  return <>{(["left", "bottom", "corner"] as const).map((edge) => <div key={edge}
    className={"ask-resize ask-resize-" + edge}
    role="separator" tabIndex={0} aria-label={"Resize dialog " + (edge === "corner" ? "bottom left" : edge)}
    aria-orientation={edge === "left" ? "vertical" : "horizontal"}
    aria-valuenow={edge === "bottom" ? sizing.size!.height : sizing.size!.width}
    aria-valuetext={sizing.size!.width + " by " + sizing.size!.height + " pixels"}
    onKeyDown={(event) => {
      if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
      event.preventDefault();
      sizing.change(sizing.size!, edge, event.key === "ArrowLeft" ? -24 : event.key === "ArrowRight" ? 24 : 0,
        event.key === "ArrowDown" ? 24 : event.key === "ArrowUp" ? -24 : 0);
    }}
    onPointerDown={(event) => {
      event.preventDefault(); event.stopPropagation();
      event.currentTarget.focus(); event.currentTarget.setPointerCapture(event.pointerId);
      drag.current = { x: event.clientX, y: event.clientY, size: sizing.size! };
    }}
    onPointerMove={(event) => {
      if (drag.current) sizing.change(drag.current.size, edge, event.clientX - drag.current.x, event.clientY - drag.current.y);
    }}
    onPointerUp={(event) => { drag.current = null; event.currentTarget.releasePointerCapture(event.pointerId); }}
    onPointerCancel={() => { drag.current = null; }}>
  </div>)}</>;
}
