"use client";
// A link that keeps a choice the reader made on the client (lib/liveQuery.ts): each of `keep` is
// read from the live address, so a sort link under the map keeps the map's current mode, and a
// pager link keeps the seat chart's color. Without scripts it is the server's own link.
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import type { ComponentProps } from "react";
import { withLive } from "@/lib/liveQuery";
import { Segmented } from "./Segmented";

export function QueryLink({ href, keep, ...rest }: Omit<ComponentProps<typeof Link>, "href"> & { href: string; keep: readonly string[] }) {
  const live = useSearchParams();
  return <Link {...rest} href={withLive(href, live, keep)} />;
}

/** A GET form's hidden input whose value follows the live address, so the form keeps a choice
 * made on the client; without scripts it holds the server's value. */
export function LiveHidden({ name, value }: { name: string; value: string | undefined }) {
  const live = useSearchParams();
  const v = live ? (live.get(name) ?? undefined) : value;
  return v ? <input type="hidden" name={name} value={v} /> : null;
}

/** A Segmented control whose links take `keep` from the live address. */
export function LiveSegmented({ keep, options, ...rest }: ComponentProps<typeof Segmented> & { keep: readonly string[] }) {
  const live = useSearchParams();
  return <Segmented {...rest} options={options.map((o) => ({ ...o, href: withLive(o.href, live, keep) }))} />;
}
