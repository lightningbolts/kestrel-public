"use client";
import { useSyncExternalStore } from "react";
import { formatDateTime, formatShortDateTime } from "@/lib/format";

const subscribe = () => () => {};
const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || null;
const serverZone = () => null;

/** The reader's own time zone once the page is in the browser; null while it renders on the server. */
export function useLocalZone(): string | null {
  return useSyncExternalStore(subscribe, localZone, serverZone);
}

/**
 * A moment shown in the reader's own time zone ("Dec 8, 2026, 11:44 AM PST"). The server cannot
 * know that zone, so it draws the legislature's and the browser swaps in the reader's at once
 * (owner, 2026-12-08: alerts show local time).
 */
export function LocalTime({ at, fallbackZone, short = false }: { at: string; fallbackZone?: string; short?: boolean }) {
  const zone = useLocalZone();
  const full = formatDateTime(at, zone ?? fallbackZone);
  return (
    <time dateTime={at} title={short ? full : undefined} suppressHydrationWarning>
      {short ? formatShortDateTime(at, zone ?? fallbackZone) : full}
    </time>
  );
}
