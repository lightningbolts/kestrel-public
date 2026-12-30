"use client";
// The quiet "Pick up where you left off" link in the footer (K-940, decision 0841; fix round). From
// the browser it reads only a public bill kept in localStorage (lib/pickUp.ts). On a workspace page
// the server passes the signed-in reader's own last bill there, read under row-level security from
// app.bill_views; private workspace history is never kept in browser storage. Hidden until there is
// something to show, so the HTML sent by the server is the same for every signed-out reader.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useLate, type Late } from "@/lib/useLate";
import { pagePickUp, readPickUp, writePickUp, type PickUp } from "@/lib/pickUp";

const PickUpContext = createContext<Late<PickUp | null | false>>(null);

/** The workspace layout's own last bill, passed to the footer without changing SiteFooter's call. It may
 * still be being read when the footer is drawn, and then answers false when there is none (K-1238). */
export function PickUpProvider({ value, children }: { value: Late<PickUp | null | false>; children: ReactNode }) {
  return <PickUpContext.Provider value={value}>{children}</PickUpContext.Provider>;
}

export function PickUpLink({ server = null }: { server?: PickUp | null }) {
  const pathname = usePathname();
  const [local, setLocal] = useState<PickUp | null>(null);
  const fromContext = useLate(useContext(PickUpContext));
  useEffect(() => {
    const path = pathname || window.location.pathname;
    const current = pagePickUp(path, document);
    if (current) writePickUp(current);
    setLocal(current ?? readPickUp());
  }, [pathname]);
  // The line is held while the answer is read, so nothing in the footer moves when it comes.
  if (!server && fromContext === undefined) return <p className="source m-0 pick-up" aria-hidden="true">{"\u00a0"}</p>;
  const item = server ?? (fromContext || local);
  if (!item) return null;
  if (pathname && item.href === pathname) return null;
  return (
    <p className="source m-0 pick-up" data-pick-up="">
      <Link href={item.href} prefetch={false}>
        Pick up where you left off: {item.label}
      </Link>
    </p>
  );
}
