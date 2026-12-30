// A link to an outside address Kestrel stored from a source (decision 0392): drawn only when the
// address is a whole http or https URL, written as the browser sends it (spaces encoded). An
// unsafe or relative address draws `fallback` (nothing by default).
import type { ReactNode } from "react";
import { safeExternalUrl } from "@/lib/url";

export function OutLink({
  href,
  className,
  rel = "noopener",
  fallback = null,
  children,
}: {
  href: string | null | undefined;
  className?: string;
  /** Null leaves the attribute out. */
  rel?: string | null;
  /** What to draw instead of the link when the address is unsafe, such as the link's own words. */
  fallback?: ReactNode;
  children: ReactNode;
}) {
  const safe = safeExternalUrl(href);
  if (!safe) return <>{fallback}</>;
  return (
    <a className={className} href={safe} rel={rel ?? undefined}>
      {children}
    </a>
  );
}
