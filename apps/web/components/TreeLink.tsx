"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { formatCount } from "@/lib/format";
import { useLate, type Late } from "@/lib/useLate";

/**
 * A folder in the workspace tree: a count, and a yellow dot when it holds new activity. Either may
 * still be being read when the tree is drawn; it then eases in beside the name (K-1238).
 */
export function TreeLink({
  href,
  label,
  count,
  isNew = false,
}: {
  href: string;
  label: string;
  count: Late<number>;
  isNew?: Late<boolean>;
}) {
  const current = usePathname() === href;
  const shown = useLate(count);
  const fresh = useLate(isNew);
  return (
    <Link className="item" href={href} aria-current={current ? "page" : undefined}>
      <span>
        {fresh ? (
          <>
            <span className={typeof isNew === "boolean" ? "dot" : "dot dot-late"} aria-hidden="true" />
            <span className="sr-only">New activity: </span>
          </>
        ) : null}
        {label}
      </span>
      <span className="count">
        {shown === undefined ? null : typeof count === "number" ? formatCount(shown) : <span className="k-arrive">{formatCount(shown)}</span>}
      </span>
    </Link>
  );
}
