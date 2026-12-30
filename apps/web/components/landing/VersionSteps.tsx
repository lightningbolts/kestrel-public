"use client";
// The two steps between SB 6228's three versions, one shown at a time (decision 0857). Without
// scripts the switch is hidden and both steps show, one under the other.
import { useState, type ReactNode } from "react";
import { SegThumb } from "@/components/SegThumb";

export function VersionSteps({ bill, names, steps }: { bill: ReactNode; names: string[]; steps: ReactNode[] }) {
  const [on, setOn] = useState(0);
  return (
    <>
      <div className="vers-bar">
        {bill}
        <div className="seg" role="group" aria-label="Step between versions">
          <SegThumb />
          {names.map((name, i) => (
            <button key={name} type="button" aria-pressed={i === on} onClick={() => setOn(i)}>
              {name}
            </button>
          ))}
        </div>
      </div>
      <div className="vers">
        {steps.map((step, i) => (
          <div key={names[i]} className="vers-step" data-off={i === on ? undefined : ""}>
            {step}
          </div>
        ))}
      </div>
    </>
  );
}
