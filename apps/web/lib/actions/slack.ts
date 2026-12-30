"use server";
// Server actions for Slack channels and Slack alert rules (K-16). Behind middleware.ts (a session
// and a rate limit); the work runs in inWorkspace. Nothing here posts to Slack.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { connectSlack, createSlackRule, disableSlack, SlackError } from "@/lib/data/slack";
import type { Settled } from "@/lib/inPlace";
import { settle } from "./settle";
import { live } from "@/lib/live/notify";

function text(form: FormData, key: string): string {
  const v = form.get(key);
  return typeof v === "string" ? v.trim() : "";
}

function all(form: FormData, key: string): string[] {
  return form.getAll(key).filter((v): v is string => typeof v === "string" && v !== "");
}

function message(error: unknown): string {
  if (error instanceof NotFound) return "That item is gone or you do not have access.";
  if (error instanceof SlackError) return error.message;
  if (error instanceof Error && /row-level security|permission denied/i.test(error.message)) {
    return "Your role does not allow this change.";
  }
  return "Something went wrong. Try again.";
}

/**
 * Back to the Slack page: ?done= for the toast, or ?error= that stays until the next submit
 * (K-324); in place, the same words as a toast or under the form (decision 0493).
 */
function back(slug: string, form: FormData | undefined, done: string, failed = false): Settled {
  revalidatePath(`/w/${slug}/settings/slack`);
  return settle(form, `/w/${slug}/settings/slack`, failed ? { error: done } : { done });
}

export async function connectSlackAction(slug: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let done = "Channel connected";
  let failed = false;
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => connectSlack(tx, text(form, "channel"), text(form, "url"))));
    await changes.send("slack");
  } catch (error) {
    done = message(error);
    failed = true;
  }
  return back(slug, form, done, failed);
}

export async function disableSlackAction(slug: string, connectionId: string, form?: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let done = "Channel turned off";
  let failed = false;
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) => disableSlack(tx, connectionId)));
    await changes.send("slack", [connectionId]);
  } catch (error) {
    done = message(error);
    failed = true;
  }
  return back(slug, form, done, failed);
}

export async function createSlackRuleAction(slug: string, form: FormData): Promise<Settled> {
  const userId = await requireUserId();
  let done = "Alert saved";
  let failed = false;
  try {
    const changes = live();
    await inWorkspace(userId, slug, changes.bind((tx) =>
      createSlackRule(tx, {
        connectionId: text(form, "connectionId"),
        watchlists: all(form, "watchlist"),
        clientId: text(form, "clientId"),
        eventTypes: all(form, "eventType"),
      })),
    );
    await changes.send("slack");
  } catch (error) {
    done = message(error);
    failed = true;
  }
  return back(slug, form, done, failed);
}
