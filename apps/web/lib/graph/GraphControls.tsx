"use client";
// The shared zoom cluster (−, %, +, Fit, Organize, Full screen) for the three canvas graphs
// (K-891, decision 0794). One copy replaces the per-component `law-web-zoom` blocks, keeping the
// exact class names and styles so nothing shifts; the % readout holds a fixed tabular-figures
// width, and Organize is disabled while there are fewer than three nodes to arrange.
import type { RefObject } from "react";

export function GraphControls({
  zoomReadoutRef,
  onZoomOut,
  onZoomIn,
  onFit,
  onOrganize,
  onToggleFullscreen,
  fullscreen,
  canOrganize,
  initialPercent = 100,
}: {
  zoomReadoutRef: RefObject<HTMLSpanElement | null>;
  onZoomOut: () => void;
  onZoomIn: () => void;
  onFit: () => void;
  onOrganize: () => void;
  onToggleFullscreen: () => void;
  fullscreen: boolean;
  /** Organize is disabled under 3 nodes (nothing to arrange). */
  canOrganize: boolean;
  initialPercent?: number;
}) {
  return (
    <div className="law-web-zoom" role="group" aria-label="Zoom">
      <button
        type="button"
        className="law-web-zoom-btn"
        aria-label="Zoom out"
        title="Zoom out (-)"
        onClick={onZoomOut}
      >
        −
      </button>
      <span ref={zoomReadoutRef} className="law-web-zoom-pct" aria-hidden="true">
        {`${initialPercent}%`}
      </span>
      <button
        type="button"
        className="law-web-zoom-btn"
        aria-label="Zoom in"
        title="Zoom in (+)"
        onClick={onZoomIn}
      >
        +
      </button>
      <button type="button" className="law-web-zoom-btn law-web-zoom-fit" title="Fit graph (0)" onClick={onFit}>
        Fit
      </button>
      <button
        type="button"
        className="law-web-zoom-btn law-web-zoom-fit"
        title="Organize layout (O)"
        disabled={!canOrganize}
        onClick={onOrganize}
      >
        Organize
      </button>
      <button
        type="button"
        className="law-web-zoom-btn law-web-zoom-fit"
        aria-pressed={fullscreen}
        title={fullscreen ? "Exit full screen (Esc)" : "Full screen"}
        onClick={onToggleFullscreen}
      >
        {fullscreen ? "Exit" : "Full screen"}
      </button>
    </div>
  );
}
