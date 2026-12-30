// GET /votes/<id>/map (K-226, decision 0305): a roll call's casts placed on their districts (or,
// on the U.S. Senate, states), for the District map's MapLibre shapes on the public and workspace
// vote pages. Public, like the vote page it draws on; the middleware's per-IP public rate limit
// applies (AGENTS.md rule 17). One index-bound query through the shared cache, tagged with the
// vote so a change to it purges this entry with the page (rule 25, decision 0036).
import * as route from "@/lib/route";
import { sharedRead, voteTag } from "@/lib/cache";
import { voteMapData } from "@/lib/data/voteMap";

export const dynamic = "force-dynamic";

const UUID = /^[0-9a-f-]{36}$/i;
const HEADERS = { "cache-control": "public, max-age=300" };

export const GET = route.public(async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!UUID.test(id)) return Response.json({ error: "No such vote." }, { status: 404 });
  try {
    const key = id.toLowerCase();
    // "vote-map-2": the entry gained the empty districts (K-233), so older entries are not read.
    const data = await sharedRead(["vote-map-2", key], (client) => voteMapData(client, key), { tags: [voteTag(key)] });
    if (!data) return Response.json({ error: "No such roll call." }, { status: 404 });
    return Response.json(data, { headers: HEADERS });
  } catch (error) {
    console.error("vote map failed", error);
    return Response.json({ error: "The districts are not loading right now." }, { status: 503, headers: { "cache-control": "no-store" } });
  }
});
