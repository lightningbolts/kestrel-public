"use client";
// Track this bill (decisions 0040 and 0046). Signed out, it links to sign-in and comes back here.
// Signed in, it puts the bill on a list: at once when the user can edit exactly one list,
// otherwise through a menu of workspaces and their lists. The same button reads Tracking, and
// choosing a checked list takes the bill off it. A user with no workspace, or an editor in a
// workspace with no list, gets a Watchlist made on the first click. Taking a bill off its last
// list deletes its positions (decision 0143), so, as in the table's Remove (K-912, decision 0813),
// the server holds it back until the reader confirms the count it names. A refusal at the Free
// plan's list or bill limit also shows the Advocate offer under the button (K-913, decision 0814).
// The button needs scripts (signed out it is a link), so the offer has no no-script path of its own.
// Signed out, the way back carries `intent=track` (K-919, decision 0820), so the click is not lost
// at sign-in. A GET never tracks anything: the returning page only focuses the button and takes the
// intent out of the address. It never opens the menu, which names the reader's workspaces and lists:
// a public page's HTML carries no such name, and the menu asks for them when the reader opens it.
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useMenuNames } from "@/components/useMenuNames";
import { PickButton, type PickGroup, type PickLink, type PickResult } from "@/components/PickButton";
import { LimitUpgrade } from "@/components/UpgradePrompt";
import { trackBillAction, trackFirstAction, untrackBillAction, type TrackResult } from "@/lib/actions/track";
import type { TrackWorkspace } from "@/lib/data/track";
import { newListKey, NEW_KEY as NEW, trackRoute } from "@/lib/pickKeys";
import { withTrackIntent } from "@/lib/trackIntent";

export { withTrackIntent };

/** The address without the intent when it asks for this button, else null. */
export function takeTrackIntent(href: string, billId: string): string | null {
  const url = new URL(href);
  if (url.searchParams.get("intent") !== "track") return null;
  const named = url.searchParams.get("track");
  if (named !== null && named !== billId) return null;
  url.searchParams.delete("intent");
  url.searchParams.delete("track");
  return `${url.pathname}${url.search}${url.hash}`;
}

/** Answers `?intent=track` once, for the Track button drawn right after it. Draws nothing itself. */
function TrackIntent({ billId }: { billId: string }) {
  const mark = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (takeTrackIntent(window.location.href, billId) === null) return;
    // After this commit's effects, so the router already follows replaceState and drops the intent
    // from its own copy of the address too.
    const timer = setTimeout(() => {
      const clean = takeTrackIntent(window.location.href, billId);
      if (clean === null) return;
      window.history.replaceState(null, "", clean);
      // Focus alone: a click would track at once, or open a menu of private names unasked.
      mark.current?.nextElementSibling?.querySelector("button")?.focus();
    }, 0);
    return () => clearTimeout(timer);
  }, [billId]);
  return <span ref={mark} hidden />;
}

export function TrackButton({
  billId,
  identifier,
  back,
  workspaces,
  small = false,
  here,
  offer = true,
  idle = "Track this bill",
}: {
  billId: string;
  identifier: string;
  back: string;
  /** null when signed out. */
  workspaces: TrackWorkspace[] | null;
  small?: boolean;
  /** The workspace whose bill page this is, so the menu does not offer the page already open. */
  here?: string;
  /** False where the plan's offer has no room (the search dialog): the toast alone says the limit. */
  offer?: boolean;
  /** A shorter label for a narrow row. */
  idle?: string;
}) {
  const { names, failed, load } = useMenuNames(back);
  // A public page leaves the names out; a workspace page has them already.
  const unnamed = names === null && (workspaces ?? []).some((w) => w.name === undefined);
  // The pages of the bill in the workspaces that track it. They live in the menu, not beside the
  // button, so tracking never adds a button to the page and moves the others (K-1225).
  const pages = (on: string[]): PickLink[] => {
    const slugs = [...new Set(on.map((k) => k.slice(0, k.indexOf("/"))))].filter((s) => s && s !== here);
    const name = (s: string) => workspaces?.find((w) => w.slug === s)?.name ?? names?.workspaces[s];
    return slugs.map((s) => ({
      href: `/w/${s}/bills/${billId}`,
      label: slugs.length > 1 && name(s) ? `Open in ${name(s)}` : "Open in workspace",
    }));
  };
  const groups = useMemo<PickGroup[]>(() => {
    if (workspaces !== null && workspaces.length === 0) {
      return [{ heading: "New workspace", items: [{ key: NEW, label: "Create workspace and Watchlist", checked: false }] }];
    }
    return (workspaces ?? []).map((w) => ({
      heading: w.name ?? names?.workspaces[w.slug] ?? "Workspace",
      items: !w.canEdit
        ? w.lists.filter((l) => l.tracked).map((l) => ({ key: `${w.slug}/${l.id}`, label: l.name ?? names?.lists[l.id] ?? "List", checked: true, fixed: true }))
        : w.lists.length === 0
          ? [{ key: newListKey(w.slug), label: "Watchlist (new list)", checked: false }]
          : w.lists.map((l) => ({ key: `${w.slug}/${l.id}`, label: l.name ?? names?.lists[l.id] ?? "List", checked: l.tracked })),
      note: !w.canEdit && !w.lists.some((l) => l.tracked) ? "Your role here cannot add bills." : undefined,
    }));
  }, [workspaces, names]);
  // The last refusal at a Free-plan limit; any other answer clears it.
  const [refusal, setRefusal] = useState<{ message: string; upgrade: NonNullable<TrackResult["upgrade"]> } | null>(null);
  // The small Track sits in a bill row or an aside, so it is the plain pill: a long list is not a
  // column of navy blocks (K-452; it was the primary pill re-skinned in bills.css).
  const cls = small ? "btn small" : "btn primary";
  /** Untrack; a removal held for its positions comes back as a question whose yes sends the count. */
  const untrack = async (slug: string, listId: string, dropPositions?: string): Promise<PickResult> => {
    const r = await untrackBillAction(slug, listId, billId, back, dropPositions);
    if (!r.held) return r;
    const held = r.held;
    const list = workspaces?.find((w) => w.slug === slug)?.lists.find((l) => l.id === listId)?.name ?? names?.lists[listId];
    return {
      ...r,
      confirm: {
        line: `Stop tracking ${identifier}${list ? ` on ${list}` : ""}?`,
        detail: held.detail,
        action: "Stop tracking",
        run: () => untrack(slug, listId, String(held.positions)),
      },
    };
  };
  if (workspaces === null) {
    const returnTo = withTrackIntent(back, small ? billId : undefined);
    return (
      <Link title="Sign in to track this bill" className={cls} href={`/sign-in?redirect_url=${encodeURIComponent(returnTo)}`} prefetch={false}>
        {idle}
      </Link>
    );
  }
  return (
    <>
      <TrackIntent billId={billId} />
      <PickButton
        idle={idle}
        active="Tracking"
        stop="Stop tracking"
        links={pages}
        what={identifier}
        groups={groups}
        small={small}
        // One list has nothing to name, so its menu opens at once.
        waiting={unnamed && (groups.length > 1 || (groups[0]?.items.length ?? 0) > 1) ? { failed, load } : undefined}
        onToggle={async (key, checked) => {
          const to = trackRoute(key, checked);
          if (to.kind === "untrack") {
            setRefusal(null);
            return untrack(to.slug, to.listId);
          }
          const result: TrackResult =
            to.kind === "first"
              ? await trackFirstAction(to.slug, billId, back)
              : await trackBillAction(to.slug, to.listId, billId, back);
          setRefusal(result.upgrade ? { message: result.message, upgrade: result.upgrade } : null);
          return result;
        }}
      />
      {refusal && offer
        ? (() => {
            const card = (
              <LimitUpgrade
                slug={refusal.upgrade.slug}
                message={refusal.message}
                viewer={refusal.upgrade.viewer}
                doing={{ what: `tracking ${identifier}`, resume: withTrackIntent(back, small ? billId : undefined) }}
                className="track-upgrade"
              />
            );
            const slot =
              typeof document === "undefined"
                ? null
                : document.querySelector<HTMLElement>("[data-track-upgrade-slot]");
            return slot ? createPortal(card, slot) : card;
          })()
        : null}
    </>
  );
}
