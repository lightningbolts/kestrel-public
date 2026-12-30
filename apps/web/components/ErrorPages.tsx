// The 404 and error pages (docs/decisions/0038-frame-and-formatting.md): one plain sentence and a
// link to the next step, inside the usual frame.
import Link from "next/link";
import { PageShell } from "./PageShell";

export function NotFoundPage({ home = "/", homeLabel = "Go to Kestrel home" }: { home?: string; homeLabel?: string }) {
  return (
    <PageShell width="reading" title="Page not found">
      <p className="lede">There is no page at this address, or the record it named has been removed.</p>
      <p>
        <Link href={home}>{homeLabel}</Link>, or <Link href="/bills">search the bills</Link>.
      </p>
    </PageShell>
  );
}
