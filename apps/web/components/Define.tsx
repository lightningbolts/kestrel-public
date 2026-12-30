// A short form with its plain-words meaning (K-940, decision 0841): <abbr title>, quietly underlined
// with dots (bill-page.css). `title` is the whole definition, one sentence at most.
import type { ReactNode } from "react";
import { splitPrefixed } from "@/lib/glossary";

export function Define({ title, children }: { title: string; children: ReactNode }) {
  return <abbr title={title}>{children}</abbr>;
}

/** "ESSB 5001" with "ESSB" defined; any other text unchanged. */
export function VersionLabel({ label }: { label: string }) {
  const split = splitPrefixed(label);
  if (!split) return <>{label}</>;
  return (
    <>
      <Define title={split.meaning}>{split.word}</Define>
      {split.rest}
    </>
  );
}
