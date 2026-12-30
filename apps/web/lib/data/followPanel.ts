// Who follows what, for the one Follow button (decision 0993): the closed button's state, which names
// no workspace, for a page or a page of search results in one read, and the open menu, read as the
// signed-in reader with their workspaces' names and their own alert in each.
import type { ClientBase } from "pg";
import { currentUserId } from "@/lib/auth";
import { asUser, bindWorkspace } from "@/lib/db";
import { emailAllowed, followAlert } from "@/lib/data/followAlerts";
import { holding, lobbyingPlaces, ruleAlert, slackChannel } from "@/lib/data/ruleFollows";
import { alertsWait, placesNameBills } from "@/lib/follow/kinds";
import {
  lobbyingNote,
  personPanel,
  targetPanel,
  type FollowPanel,
  type FollowPlace,
  type FollowRef,
  type PanelPlace,
} from "@/lib/follow/panel";

export const followKey = (ref: FollowRef): string => `${ref.kind}:${ref.target}`;

/** Every workspace of the reader, and whether it follows each of these, on their own transaction. */
export async function followPlacesOn(client: ClientBase, userId: string, refs: FollowRef[]): Promise<Map<string, FollowPlace[]>> {
  const { rows } = await client.query<{ slug: string; role: string; held: string[] }>(
    `select w.slug, m.role,
            array(select 'person:' || f.person_id from app.follows f
                   where f.workspace_id = w.id and f.person_id = any($2::uuid[])
                  union all
                  select r.kind || ':' || r.target from app.rule_follows r
                    join unnest($3::text[], $4::text[]) t(kind, target) on t.kind = r.kind and t.target = r.target
                   where r.workspace_id = w.id) as held
       from app.workspaces w
       join app.memberships m on m.workspace_id = w.id and m.user_id = $1
      where w.deleted_at is null
      order by w.name`,
    [
      userId,
      refs.filter((r) => r.kind === "person").map((r) => r.target),
      refs.filter((r) => r.kind !== "person").map((r) => r.kind),
      refs.filter((r) => r.kind !== "person").map((r) => r.target),
    ],
  );
  return new Map(
    refs.map((ref) => [
      followKey(ref),
      rows.map((w) => ({
        slug: w.slug,
        canEdit: ["owner", "admin", "editor"].includes(w.role),
        following: w.held.includes(followKey(ref)),
      })),
    ]),
  );
}

/**
 * A public page's Follow button: what it follows, the way back, and the reader's places, null when
 * signed out, when nothing is read. Read for this reader and never cached: a signed-in request never
 * takes a page from the edge (lib/edgeCache.ts).
 */
export async function followProps(ref: FollowRef, back: string): Promise<FollowRef & { back: string; places: FollowPlace[] | null }> {
  const userId = await currentUserId();
  if (!userId) return { ...ref, back, places: null };
  const places = await asUser(userId, (_db, client) => followPlacesOn(client, userId, [ref]), { readOnly: true });
  return { ...ref, back, places: places.get(followKey(ref)) ?? [] };
}

export async function followPanel(userId: string, ref: FollowRef): Promise<FollowPanel> {
  return asUser(
    userId,
    async (db, client) => {
      const held = (await followPlacesOn(client, userId, [ref])).get(followKey(ref)) ?? [];
      const target = ref.kind === "person" ? null : { kind: ref.kind, target: ref.target };
      const filed = target ? await lobbyingPlaces(client, target) : [];
      const places: PanelPlace[] = [];
      for (const place of held) {
        const tx = await bindWorkspace(db, client, userId, place.slug);
        const guest = tx.ws.role === "guest";
        let alert: PanelPlace["alert"] = null;
        if (!target) {
          if (place.following && !guest) alert = personPanel(await followAlert(tx, ref.target), !emailAllowed(tx.ws.plan));
        } else if (!alertsWait(target) && (guest ? (await holding(tx, target)).listed : place.following)) {
          alert = targetPanel(target.kind, await ruleAlert(tx, target), {
            paid: tx.ws.plan !== "public",
            slack: (await slackChannel(tx))?.name ?? null,
            namesBills: target.kind !== "lobbyist" && placesNameBills(filed),
          });
        }
        places.push({ ...place, name: tx.ws.name, alert });
      }
      return { places, note: lobbyingNote(filed) };
    },
    { readOnly: true },
  );
}
