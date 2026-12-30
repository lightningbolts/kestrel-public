// Who may read a bill alert (K-975, decision 0872): the app's own check (AGENTS.md rule 16), beside
// the policies deliveries_own and deliveries_mark_read. A delivery is its user's while they belong
// to the workspace it came from; a client guest's only while its bill is on one of their own
// client's open lists. Every read or mark of app.deliveries goes through one of these fragments.
import { OPEN_ITEMS } from "@/lib/data/openItems";

/**
 * Predicate: the bill of delivery `d` is on an open list of the client `client` in `workspace`.
 * `offset 0` keeps it a lookup per row, and `coalesce` keeps the client out of the index choice, so
 * each row reads the one bill's items; Postgres could otherwise read the client's whole list.
 */
export const onClientList = (d: string, workspace: string, client: string) =>
  `exists (select 1 from ${OPEN_ITEMS}
            where wi.workspace_id = ${workspace} and coalesce(wi.client_id = ${client}, false)
              and wi.bill_id = (select gk.bill_id from core.event_keys gk where gk.id = ${d}.event_id)
           offset 0)`;

/**
 * A `with` item named `mine`: the live workspaces of the user in `user`, read once per query, with
 * the client a guest is limited to. Join it with IN_MINE.
 */
export const myWorkspaces = (user: string) =>
  `mine as materialized (
     select w.id, w.name, w.slug, m.role, m.client_id
       from app.memberships m join app.workspaces w on w.id = m.workspace_id and w.deleted_at is null
      where m.user_id = ${user})`;

/**
 * Joins delivery `d` to its workspace `w` in `mine`. Lateral with a limit, so Postgres always walks
 * the deliveries newest first and stops at the query's own limit; as a plain join it could start
 * from the workspaces and read the user's whole history.
 */
export const IN_MINE = "cross join lateral (select * from mine where mine.id = d.workspace_id limit 1) w";

/** Predicate for `app.deliveries d ${IN_MINE}`. */
export const READABLE = `(w.role <> 'guest' or ${onClientList("d", "w.id", "w.client_id")})`;

/**
 * Predicate for a change to app.deliveries, under its own name, by the user in `user`. A member's
 * workspaces are read once for the whole statement.
 */
export const changeableBy = (user: string) =>
  `case when deliveries.workspace_id = any (array(select m.workspace_id from app.memberships m
                                                   where m.user_id = ${user} and m.role <> 'guest')) then true
        else exists (select 1 from app.memberships m
                      where m.user_id = ${user} and m.workspace_id = deliveries.workspace_id and m.role = 'guest'
                        and ${onClientList("deliveries", "m.workspace_id", "m.client_id")}
                     offset 0) end`;
