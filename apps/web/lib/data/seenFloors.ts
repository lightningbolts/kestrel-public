// The SQL behind "new since you last looked" (lib/data/seen.ts explains the rule, decision 0040), in
// one place, so the count on a folder and the page that lists every new action never disagree
// (K-1068). `ws` and `user` are the caller's placeholders; `only` narrows the items by bill.
export const floorsCte = (ws: string, user: string, only = "true") => `marks as (
       select kind, target_id, seen_at from app.seen_marks
        where workspace_id = ${ws} and user_id = ${user}),
     items as (
       select i.bill_id, i.watchlist_id, i.client_id, i.added_at
         from app.watchlist_items i
         join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
        where i.workspace_id = ${ws} and (${only})),
     floors as (
       select i.bill_id,
              greatest(
                min(i.added_at),
                (select m.joined_at from app.memberships m where m.workspace_id = ${ws} and m.user_id = ${user}),
                max(ml.seen_at), max(mc.seen_at),
                (select s.seen_at from marks s where s.kind = 'bill' and s.target_id = i.bill_id),
                (select s.seen_at from marks s where s.kind = 'workspace' and s.target_id = ${ws})) as floor
         from items i
         left join marks ml on ml.kind = 'list' and ml.target_id = i.watchlist_id
         left join marks mc on mc.kind = 'client' and mc.target_id = i.client_id
        group by i.bill_id)`;
