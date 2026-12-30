"use client";
// Live sync in the workspace frame (K-438, decision 0496): a teammate's change, or this user's in
// another tab, shows here within about two seconds with no reload. The socket only says what kind
// of thing changed; the page re-reads through router.refresh, which keeps scroll, focus, typed
// input and open menus. lib/live/client.ts holds the logic.
import { useRouter } from "next/navigation";
import { useEffect, useTransition } from "react";
import { installTabHeader, LiveClient, tabId, type SocketLike } from "@/lib/live/client";

export function LiveSync({ slug }: { slug: string }) {
  const router = useRouter();
  const [, startTransition] = useTransition();
  useEffect(() => {
    const Socket = (window as { WebSocket?: new (url: string) => SocketLike }).WebSocket;
    if (!Socket) return;
    const id = tabId();
    installTabHeader(window, id);
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const client = new LiveClient({
      url: `${proto}//${window.location.host}/w/${encodeURIComponent(slug)}/live`,
      tabId: id,
      pathname: () => window.location.pathname,
      refresh: () => startTransition(() => router.refresh()),
      WebSocket: Socket,
      hidden: () => document.visibilityState === "hidden",
      // A refresh waits while a dialog is open, so it never changes what the dialog is about.
      blocked: () => document.querySelector("dialog[open]") !== null,
    });
    client.start();
    const wake = () => client.wake();
    const shown = () => {
      if (document.visibilityState === "visible") client.wake();
    };
    window.addEventListener("focus", wake);
    window.addEventListener("online", wake);
    document.addEventListener("visibilitychange", shown);
    return () => {
      window.removeEventListener("focus", wake);
      window.removeEventListener("online", wake);
      document.removeEventListener("visibilitychange", shown);
      client.stop();
    };
  }, [slug, router]);
  return null;
}
