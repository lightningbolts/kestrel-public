"use client";
// A navigation link that marks itself aria-current="page" on its own section. `exact` matches the
// path alone (the home page); otherwise the link's path and anything under it count. data-label
// repeats a text label for the header's bold current link (decision 0447).
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

export function isCurrent(pathname: string, href: string, exact = false): boolean {
  if (exact || href === "/") return pathname === href;
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function NavLink({
  href,
  exact,
  except,
  also,
  className,
  onClick,
  children,
}: {
  href: string;
  exact?: boolean;
  /** A page under this one that has its own link, so only that link is marked there. */
  except?: string;
  /** Another page this link stands for, so the link is marked there too. */
  also?: string;
  className?: string;
  /** Runs on a click, for a menu that closes when a link in it is followed. */
  onClick?: () => void;
  children: ReactNode;
}) {
  const pathname = usePathname() ?? "";
  const here = isCurrent(pathname, href, exact) || Boolean(also && isCurrent(pathname, also));
  return (
    <Link
      href={href}
      className={className}
      onClick={onClick}
      aria-current={here && !(except && isCurrent(pathname, except)) ? "page" : undefined}
      // The label again for CSS, which holds the bold width of a header link so marking it current moves nothing.
      data-label={typeof children === "string" ? children : undefined}
    >
      {children}
    </Link>
  );
}
