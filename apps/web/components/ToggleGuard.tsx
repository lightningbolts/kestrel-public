"use client";
// Tells the <head> toggle guard that the root layout has hydrated (K-645, K-673, lib/toggleGuard.ts).
// It sits last in the root layout, so its effect runs after the rest of the first render's
// effects. From then on the guard replays a held toggle as soon as React has hydrated it (a page's
// content can hydrate seconds after the root). When the held element has left the document, or a
// replay was taken but its address never arrived (K-675, K-676), it sends the address through this
// router, without scrolling.
import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { HYDRATED_ATTR, toggleGuard } from "@/lib/toggleGuard";

export function ToggleGuard() {
  const router = useRouter();
  useEffect(() => {
    const guard = toggleGuard();
    if (guard) guard.hydrated((href) => router.push(href, { scroll: false }));
    else document.documentElement.setAttribute(HYDRATED_ATTR, "");
  }, [router]);
  return null;
}
