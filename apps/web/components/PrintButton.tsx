"use client";
// Opens the browser's print dialog for the page. The print stylesheet (globals.css, @media print)
// hides the folder tree, the account bar, and anything marked .no-print.
export function PrintButton({ label = "Print" }: { label?: string }) {
  return (
    <button className="btn no-print" type="button" onClick={() => window.print()}>
      {label}
    </button>
  );
}
