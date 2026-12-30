"use client";
import { useSearchParams } from "next/navigation";
import type { ReactNode } from "react";
import { Segmented } from "./Segmented";

/** The query parameter that holds the chosen length. */
export const LENGTH_PARAM = "summary";

/**
 * The segmented control over the summary lengths (K-61, decision 0072). Every segment is a link to
 * the page with `?summary=<length>`, so without scripts a click loads the page with that length
 * and the first load shows the default. With scripts a click swaps the panel in place, keeps the
 * scroll position, and updates the address, which Next.js keeps its router in step with.
 *
 * The live `summary` parameter, when it names a length this version has, is the source of truth,
 * the way Tabs does it: after Back from the text page the restored address shows its own length,
 * not the one the server first chose. `initial` covers an address with no usable parameter.
 */
export function LengthSwitch({
  options,
  initial,
  panels,
}: {
  options: { value: string; label: string; href: string }[];
  initial: string;
  panels: Record<string, ReactNode>;
}) {
  const search = useSearchParams();
  const known = (v: string | null | undefined) => (v && Object.hasOwn(panels, v) ? v : null);
  const current = known(search?.get(LENGTH_PARAM)) ?? known(initial) ?? options[0]?.value ?? initial;
  return (
    <>
      {options.length > 1 ? (
        <div className="view-switch">
          <Segmented
            label="Summary length"
            current={current}
            options={options}
            onNavigate={(href) => {
              const value = known(new URL(href, window.location.href).searchParams.get(LENGTH_PARAM));
              if (!value || value === current) return;
              window.history.replaceState(window.history.state, "", href);
            }}
          />
        </div>
      ) : null}
      {panels[current]}
    </>
  );
}
