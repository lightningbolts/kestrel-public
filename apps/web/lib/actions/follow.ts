"use server";
// Follow, Unfollow, and the follower's own alert, for a legislator and for everything else that can
// be followed (decision 0993). One set of actions behind the one Follow button
// (components/FollowButton.tsx). Posted from public pages, so each checks the session itself and does
// its work in inWorkspace, which writes the audit log.
import { revalidatePath } from "next/cache";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { followPerson, unfollowPerson } from "@/lib/data/follows";
import { saveFollowAlert } from "@/lib/data/followAlerts";
import { followPanel } from "@/lib/data/followPanel";
import { inPersonalWorkspace } from "@/lib/data/personal";
import { followTarget, saveRuleAlert, unfollowTarget } from "@/lib/data/ruleFollows";
import { isFollowChannel, isFollowEvent } from "@/lib/followAlertKinds";
import { RULE_CHANNEL_KEYS, type RuleChannel } from "@/lib/follow/kinds";
import { parseFollow, type AlertSetting, type FollowPanel, type FollowRef } from "@/lib/follow/panel";
import { live } from "@/lib/live/notify";
import { failure, safeBack } from "./refusal";

export type FollowResult = { ok: boolean; message: string; key?: string };

const GONE: FollowResult = { ok: false, message: "That record is not in Kestrel." };

/** The menu, read when its reader opens it: their own workspaces and alerts, by name. */
export async function followPanelAction(kind: string, target: string, back: string): Promise<FollowPanel> {
  const userId = await requireUserId(safeBack(back));
  const ref = parseFollow(kind, target);
  return ref ? followPanel(userId, ref) : { places: [], note: null };
}

async function follow(tx: WorkspaceTx, ref: FollowRef): Promise<string> {
  return ref.kind === "person" ? followPerson(tx, ref.target) : (await followTarget(tx, { kind: ref.kind, target: ref.target })).label;
}

/** Follow or unfollow in one workspace. `slug` null makes the reader's first one (decision 0046). */
export async function setFollowAction(
  slug: string | null,
  kind: string,
  target: string,
  on: boolean,
  back: string,
): Promise<FollowResult> {
  const userId = await requireUserId(safeBack(back));
  const ref = parseFollow(kind, target);
  if (!ref) return GONE;
  try {
    const changes = live();
    const work = changes.bind(async (tx: WorkspaceTx) => {
      if (on) return { slug: tx.ws.slug, message: `Following ${await follow(tx, ref)}` };
      if (ref.kind === "person") return { slug: tx.ws.slug, message: `Stopped following ${await unfollowPerson(tx, ref.target)}` };
      await unfollowTarget(tx, { kind: ref.kind, target: ref.target });
      return { slug: tx.ws.slug, message: "Stopped following" };
    });
    const done = slug === null ? await inPersonalWorkspace(userId, work) : await inWorkspace(userId, slug, work);
    await changes.send("follow", [ref.target]);
    revalidatePath(`/w/${done.slug}`, "layout");
    return { ok: true, message: done.message, key: done.slug };
  } catch (error) {
    return failure(error);
  }
}

/** Save the reader's own alert on a followed thing in one workspace. */
export async function saveAlertAction(
  slug: string,
  kind: string,
  target: string,
  setting: AlertSetting,
  back: string,
): Promise<FollowResult> {
  const userId = await requireUserId(safeBack(back));
  const ref = parseFollow(kind, target);
  if (!ref) return GONE;
  const on = setting?.on === true;
  const events = Array.isArray(setting?.events) ? setting.events.map(String) : [];
  const channels = Array.isArray(setting?.channels) ? setting.channels.map(String) : [];
  try {
    const changes = live();
    await inWorkspace(
      userId,
      slug,
      changes.bind(async (tx) => {
        if (ref.kind === "person") {
          await saveFollowAlert(tx, ref.target, { on, events: events.filter(isFollowEvent), channels: channels.filter(isFollowChannel) });
          return;
        }
        await saveRuleAlert(tx, { kind: ref.kind, target: ref.target }, {
          on,
          events,
          channels: channels.filter((c): c is RuleChannel => (RULE_CHANNEL_KEYS as string[]).includes(c)),
          cadence: setting.cadence === "daily" ? "daily" : "instant",
        });
      }),
    );
    // An alert is the reader's own: only their other tabs hear of it.
    await changes.send("follow", [ref.target], "self");
    revalidatePath(`/w/${slug}`, "layout");
    return { ok: true, message: on ? "Alert saved" : "Alert turned off" };
  } catch (error) {
    return failure(error);
  }
}
