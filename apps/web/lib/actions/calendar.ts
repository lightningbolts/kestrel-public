"use server";
// Make, replace, and revoke the signed-in member's calendar feed (K-940, decision 0841). The new
// token is returned once, inside the answer, as ready-made links; it is never stored or logged.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { createFeed, revokeFeed } from "@/lib/data/calendarFeed";
import { feedLinks } from "@/lib/calendarFeed";
import { siteUrl } from "@/lib/site";

export type FeedState = {
  active: boolean;
  /** Present only in the answer to Make or Replace: the one time the links are shown. */
  links?: ReturnType<typeof feedLinks>;
  message?: string;
  error?: string;
};

export async function feedAction(slug: string, prev: FeedState, form: FormData): Promise<FeedState> {
  const userId = await requireUserId();
  const op = form.get("op");
  try {
    if (op === "revoke") {
      const had = await inWorkspace(userId, slug, (tx) => revokeFeed(tx));
      revalidatePath(`/w/${slug}/settings/alerts`);
      return { active: false, message: had ? "The calendar link is revoked. Calendars that used it stop updating." : "There was no calendar link to revoke." };
    }
    const token = await inWorkspace(userId, slug, (tx) => createFeed(tx));
    revalidatePath(`/w/${slug}/settings/alerts`);
    return { active: true, links: feedLinks(siteUrl(), token), message: prev.active ? "Made a new link. The old one no longer works." : "Made your calendar link." };
  } catch (error) {
    if (error instanceof NotFound) return { ...prev, error: "That workspace is gone or you do not have access." };
    return { ...prev, error: error instanceof Error && /guest/i.test(error.message) ? error.message : "Something went wrong. Try again." };
  }
}
