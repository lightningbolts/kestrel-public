// The first load of a workspace page (K-1235, decision 1003; K-1238, decision 1005). Opened from an
// address, a bookmark, or a sign-in, the workspace's bar and folders go out as soon as the reader's
// access is checked, with the page's own skeleton beside them, and the page cross-fades in when its
// reads are done (lib/reveal.ts). Nothing waits to see whether the page is quick: that wait was a
// blank window, and a quick page then arrived in one frame with no motion.
//
// - Only a document load streams. A click or a view switch inside the workspace waits for the whole
//   page as before, so the page on screen stays until the next one is here (decision 0810).
// - Only for a page that calls neither notFound() nor redirect() itself: once the frame is sent, the
//   status is 200. A reader outside the workspace is still refused first, by the layout around it.
import type { ReactNode } from "react";
import { headers } from "next/headers";
import { FirstLoadFrame } from "@/components/FirstLoadFrame";
import { RouteSkeleton } from "@/components/PageSkeleton";
import type { SkeletonRoute } from "@/lib/page-loading";

/** True for a page opened as a document; the router's own fetches say "empty". */
async function opensDocument(): Promise<boolean> {
  try {
    return (await headers()).get("sec-fetch-dest") === "document";
  } catch {
    return false; // no request (a test)
  }
}

/** The page's skeleton until `page` is ready, or the whole page when the router asked for it. */
export async function firstLoad(route: SkeletonRoute, page: Promise<Awaited<ReactNode>>): Promise<ReactNode> {
  page.catch(() => undefined); // it is read below; this keeps an early failure from going unhandled
  if (await opensDocument()) {
    return (
      <FirstLoadFrame late skeleton={<RouteSkeleton route={route} />}>
        <Late page={page} />
      </FirstLoadFrame>
    );
  }
  return (
    <FirstLoadFrame late={false} skeleton={null}>
      {await page}
    </FirstLoadFrame>
  );
}

async function Late({ page }: { page: Promise<Awaited<ReactNode>> }) {
  return page;
}
