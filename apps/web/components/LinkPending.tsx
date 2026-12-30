"use client";
// A pager link's sign that its page is on the way (K-198). A pager link keeps the reader's place,
// so with no skeleton nothing on screen would answer the click until the next rows arrive. Inside a
// next/link <Link>, this shows a small spinner after the label while that link's navigation is
// pending. It takes the same width either way, so the line never shifts.
import { useLinkStatus } from "next/link";

export function LinkPending() {
  const { pending } = useLinkStatus();
  return <span className="link-pending" data-pending={pending || undefined} aria-hidden="true" />;
}
