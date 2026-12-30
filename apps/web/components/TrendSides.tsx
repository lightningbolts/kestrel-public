"use client";
import { useState, type ReactNode } from "react";
import { Segmented } from "./Segmented";

/**
 * The position switch of the pipeline trend. Every position is already drawn by the server, so a
 * click only shows another one and rewrites the address (so a reload or a shared link keeps the
 * choice). It asks the server for nothing, so the page does not reload, show its loading state, or
 * jump back to the top (design spec section 2).
 */
export function TrendSides({
  initial,
  label,
  options,
  panels,
}: {
  initial: string;
  label: string;
  options: { value: string; label: string; href: string }[];
  panels: Record<string, ReactNode>;
}) {
  const [side, setSide] = useState(initial);
  const pick = (href: string) => {
    const value = options.find((o) => o.href === href)?.value;
    if (!value) return;
    setSide(value);
    window.history.replaceState(window.history.state, "", href);
  };
  return (
    <>
      <div className="view-switch" data-trend-side="" data-own-nav="">
        <Segmented label={label} current={side} options={options} onNavigate={pick} />
      </div>
      {options.map((o) => (
        <div key={o.value} hidden={o.value !== side} data-trend-side-panel={o.value}>
          {panels[o.value]}
        </div>
      ))}
    </>
  );
}
