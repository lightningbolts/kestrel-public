// Where the signed-in reader tracks or follows each search result (K-1225), for the Track and Follow
// buttons on the rows: the bills in one read, everything else in one more, on one connection as the
// reader. It names no workspace or list; an open menu asks for those (K-919).
import { asUser } from "@/lib/db";
import { followKey, followPlacesOn } from "@/lib/data/followPanel";
import { targetsForBill, trackTargetsOn, withoutNames } from "@/lib/data/track";
import type { SearchItem } from "@/lib/search";

export async function withReader(userId: string, items: SearchItem[]): Promise<void> {
  const bills = items.filter((i) => i.kind === "bills");
  const refs = items.flatMap((i) => i.follow ?? []);
  if (bills.length === 0 && refs.length === 0) return;
  await asUser(
    userId,
    async (_db, client) => {
      const tracks = bills.length > 0 ? await trackTargetsOn(client, userId, bills.map((b) => b.id)) : null;
      const places = refs.length > 0 ? await followPlacesOn(client, userId, refs) : null;
      for (const b of bills) b.tracks = withoutNames(targetsForBill(tracks!, b.id));
      for (const i of items) if (i.follow) i.places = places!.get(followKey(i.follow));
    },
    { readOnly: true },
  );
}
