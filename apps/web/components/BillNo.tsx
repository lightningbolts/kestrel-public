// A bill number link inside the workspace. When the bill has events after the user's last look,
// the number carries the yellow --hl highlight (design spec section 7, decision 0040): the only
// place yellow appears, apart from the folder dot. Screen readers hear "new" too.
import Link from "next/link";

export function BillNo({
  href,
  identifier,
  isNew,
  prefetch,
  title,
}: {
  href: string;
  identifier: string;
  isNew: boolean;
  /** False in a long list, where prefetching every row costs more than it saves (K-415). */
  prefetch?: false;
  /** The bill's full title where a table clamps it (K-1044): the tooltip shows it as focus lands. */
  title?: string;
}) {
  return (
    <Link className={isNew ? "bill-no hl" : "bill-no"} href={href} prefetch={prefetch} title={title}>
      {identifier}
      {isNew ? <span className="sr-only"> (new since you last looked)</span> : null}
    </Link>
  );
}

