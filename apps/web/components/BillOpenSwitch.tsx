"use client";
// The "Open bills in" switch in the footer (K-164, decision 0222): Full page, the default, or
// Preview in the side panel. It sets this browser's cookie at once and, for a signed-in reader,
// saves the choice on their account. BillOpenSync, in the workspace layout, copies a saved choice
// back into the cookie, so it follows the reader to another browser.
import { useEffect, useId, useState } from "react";
import { saveBillOpenAction } from "@/lib/actions/billOpen";
import {
  BILL_OPEN_CHOICES,
  BILL_OPEN_DEFAULT,
  BILL_OPEN_EVENT,
  currentBillOpen,
  storeBillOpen,
  type BillOpen,
} from "@/lib/billOpen";
import { SegThumb } from "@/components/SegThumb";

/** The current choice, kept in step with every other switch on the page. */
export function useBillOpen(): BillOpen {
  const [mode, setMode] = useState<BillOpen>(BILL_OPEN_DEFAULT);
  useEffect(() => {
    // The cookie is outside React; read it once after mount, then follow the change event.
    setMode(currentBillOpen());
    const on = () => setMode(currentBillOpen());
    window.addEventListener(BILL_OPEN_EVENT, on);
    return () => window.removeEventListener(BILL_OPEN_EVENT, on);
  }, []);
  return mode;
}

/** Set the choice here and, when signed in, on the account. */
export function chooseBillOpen(value: BillOpen): void {
  storeBillOpen(value);
  void saveBillOpenAction(value).catch(() => undefined);
}

export function BillOpenSwitch() {
  const mode = useBillOpen();
  const id = useId();
  return (
    <div className="bill-open">
      <span id={id} className="note">
        Open bills in
      </span>
      <div className="seg" role="group" aria-labelledby={id}>
        <SegThumb />
        {BILL_OPEN_CHOICES.map((c) => (
          <button key={c.value} type="button" aria-pressed={mode === c.value} onClick={() => chooseBillOpen(c.value)}>
            {c.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Copies the signed-in reader's saved choice into this browser's cookie when they differ. */
export function BillOpenSync({ value }: { value: BillOpen }) {
  useEffect(() => {
    if (currentBillOpen() !== value) storeBillOpen(value);
  }, [value]);
  return null;
}
