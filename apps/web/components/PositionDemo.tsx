"use client";
// Try a position on a real bill (K-940, decision 0841). The bill is read live from core by a
// server action; the reader picks a position and sees the alert and the
// client line it would produce. It saves nothing and sends nothing: the choice lives in this
// component's state only. It needs scripts, and says so while it waits.
import { useEffect, useState } from "react";
import { demoBillAction } from "@/lib/actions/demo";
import { GRADE_HELP, GRADE_LABELS, type Grade } from "@kestrel/schema/positions";
import { MenuSelect } from "@/components/MenuSelect";
import { DEMO_DEFAULT, DEMO_GRADES, demoLines, type DemoBill } from "@/lib/forOrgDemo";

export function PositionDemo() {
  // undefined while the bill is read, null when Kestrel has none loaded.
  const [bill, setBill] = useState<DemoBill | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    demoBillAction().then(
      (b) => live && setBill(b),
      () => live && setBill(null),
    );
    return () => {
      live = false;
    };
  }, []);
  if (bill === undefined) {
    return (
      <div className="position-demo" aria-busy="true">
        <p className="note">Pulling a bill from Kestrel&apos;s records. This example requires scripts to run.</p>
      </div>
    );
  }
  if (bill === null) return <p className="empty">No bill loaded yet, so there&apos;s nothing to try here.</p>;
  return <Demo bill={bill} />;
}

// The site's position menu (PositionSelect): each grade with its help line, the closed button in
// the grade's mark (K-964).
const DEMO_OPTIONS = DEMO_GRADES.map((g) => ({ value: g, label: GRADE_LABELS[g], help: GRADE_HELP[g] }));
const demoMark = (g: string) => `pos-mark pos-${g}`;

export function Demo({ bill }: { bill: DemoBill }) {
  const [grade, setGrade] = useState<Grade>(DEMO_DEFAULT);
  const { alert, client } = demoLines(bill, grade);
  return (
    <div className="position-demo">
      <div className="demo-in">
        <p className="note">
          This is a real public bill from {bill.place}, pulled from Kestrel&apos;s records. Nothing you pick here is saved.
        </p>
        <p className="demo-bill">
          <a href={bill.href}>
            <strong>{bill.identifier}</strong>
          </a>
          , {bill.title}
        </p>
        <p className="note">
          {bill.status}. Last action on {bill.lastActionOn}: {bill.lastAction}
        </p>
        <div className="demo-pick">
          <span className="label">Your position on this bill</span>
          <MenuSelect
            label="Your position on this bill"
            options={DEMO_OPTIONS}
            value={grade}
            markClass={demoMark}
            onChange={(v) => setGrade(v as Grade)}
          />
        </div>
      </div>
      <div className="demo-out">
        <h3 className="demo-head">The alert you&apos;d get</h3>
        <p id="demo-alert" className="demo-line" aria-live="polite">{alert}</p>
        <h3 className="demo-head">What goes to your client</h3>
        <p id="demo-client" className="demo-line" aria-live="polite">{client}</p>
        <p className="source">
          From the {bill.place} legislature via Kestrel, as of {bill.asOf}.
        </p>
      </div>
    </div>
  );
}
