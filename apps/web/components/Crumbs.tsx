// Breadcrumbs (design spec section 4): a labelled navigation landmark whose first crumb links home,
// with a Back link before it (decision 0058). A plain string such as "Kestrel / Bills" gets its
// "Kestrel" root turned into that link.
import Link from "next/link";
import { Children, isValidElement, type ReactNode } from "react";
import { BackLink } from "./BackLink";

/** The href of the last link among the crumbs: the page one level up. */
export function upHref(node: ReactNode): string | null {
  let last: string | null = null;
  Children.forEach(node, (child) => {
    if (!isValidElement(child)) return;
    const props = child.props as { href?: unknown; children?: ReactNode };
    if (typeof props.href === "string") last = props.href;
    else {
      const inner = upHref(props.children);
      if (inner) last = inner;
    }
  });
  return last;
}

export function Crumbs({ children }: { children: ReactNode }) {
  let body = children;
  if (typeof children === "string" && children.startsWith("Kestrel / ")) {
    body = (
      <>
        <Link href="/">Kestrel</Link>
        {children.slice("Kestrel".length)}
      </>
    );
  }
  const up = upHref(body);
  return (
    <nav aria-label="Breadcrumb" className="crumbs-row">
      {up ? <BackLink up={up} /> : null}
      <p className="crumbs">{body}</p>
    </nav>
  );
}
