"use server";
// Topic alerts (K-634, decision 0653): preview, save, turn on or off, and remove one member's own
// alert, from the Your alerts tab. Each runs behind middleware.ts (a session and a rate limit),
// looks up the user again, and works in inWorkspace, which applies row-level security and writes
// the audit log. No language model is called: the sentence is read by plain rules.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import {
  draftOfForm,
  previewTopicAlert,
  PreviewTimedOut,
  removeTopicAlert,
  saveTopicAlert,
  setTopicAlertOn,
  TopicAlertRefused,
  type TopicAlert,
  type TopicPreview,
} from "@/lib/data/topicAlerts";
import { TOPIC_COPY } from "@/lib/topicAlertCopy";

export type TopicResult = { ok: true; message: string; alert?: TopicAlert } | { ok: false; message: string };
export type PreviewResult = { ok: true; preview: TopicPreview } | { ok: false; message: string };

function failure(error: unknown): { ok: false; message: string } {
  if (error instanceof TopicAlertRefused) return { ok: false, message: error.message };
  if (error instanceof NotFound) return { ok: false, message: "That workspace is gone or you do not have access." };
  console.error("topic alert:", error);
  return { ok: false, message: "Something went wrong. Try again." };
}

export async function previewTopicAlertAction(slug: string, form: FormData): Promise<PreviewResult> {
  const userId = await requireUserId(`/w/${slug}/settings/alerts`);
  try {
    const preview = await inWorkspace(userId, slug, (tx) => previewTopicAlert(tx, draftOfForm(form)));
    return { ok: true, preview };
  } catch (error) {
    if (error instanceof PreviewTimedOut) {
      return { ok: false, message: TOPIC_COPY.previewTimeout };
    }
    return failure(error);
  }
}

export async function saveTopicAlertAction(slug: string, key: string | null, form: FormData): Promise<TopicResult> {
  const userId = await requireUserId(`/w/${slug}/settings/alerts`);
  try {
    const alert = await inWorkspace(userId, slug, (tx) => saveTopicAlert(tx, key, draftOfForm(form)));
    revalidatePath(`/w/${slug}/settings/alerts`);
    return { ok: true, message: key ? TOPIC_COPY.saved : TOPIC_COPY.added, alert };
  } catch (error) {
    return failure(error);
  }
}

export async function setTopicAlertOnAction(slug: string, key: string, on: boolean): Promise<TopicResult> {
  const userId = await requireUserId(`/w/${slug}/settings/alerts`);
  try {
    const alert = await inWorkspace(userId, slug, (tx) => setTopicAlertOn(tx, key, on === true));
    revalidatePath(`/w/${slug}/settings/alerts`);
    return { ok: true, message: alert.on ? TOPIC_COPY.turnedOn : TOPIC_COPY.turnedOff, alert };
  } catch (error) {
    return failure(error);
  }
}

export async function removeTopicAlertAction(slug: string, key: string): Promise<TopicResult> {
  const userId = await requireUserId(`/w/${slug}/settings/alerts`);
  try {
    await inWorkspace(userId, slug, (tx) => removeTopicAlert(tx, key));
    revalidatePath(`/w/${slug}/settings/alerts`);
    return { ok: true, message: TOPIC_COPY.removed };
  } catch (error) {
    return failure(error);
  }
}
