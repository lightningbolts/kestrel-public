"use client";
// Opens a page of this site through the router, so the document stays and only the page changes
// (K-645, decision 0657). For code that navigates outside a link, such as a click on a map shape or
// a graph node. A plain page load (window.location) is only for a recorded reason;
// scripts/checks/soft_nav.py lists the allowed ones. The router comes from context, not
// useRouter, so a component still renders where no router is mounted (a markup test).
import { useCallback, useContext } from "react";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";

export function useSoftNav(): (href: string, options?: { scroll?: boolean }) => void {
  const router = useContext(AppRouterContext);
  return useCallback((href: string, options?: { scroll?: boolean }) => (options ? router?.push(href, options) : router?.push(href)), [router]);
}
