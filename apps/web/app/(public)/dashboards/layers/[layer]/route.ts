// GET /dashboards/layers/<congress|upper|lower> (K-27): the districts of one layer for every state,
// for the national map's Districts view, which loads a layer only when it is first shown. Public,
// like the dashboards; the middleware's per-IP public rate limit applies (AGENTS.md rule 17). It
// reads the precomputed district rows only (rule 25), through the shared cache.
//
// ?part=<n> (K-643, decision 0655) returns one part of the layer, a batch of whole maps, with the
// layer's part count, so the map draws the districts as the parts arrive. Each part is its own
// cache entry. With no part the whole layer comes back, as before.
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { layerData, layerPart } from "@/lib/data/dashboards";
import { isLayer } from "@/lib/map/modes";
import { readBillType } from "@/lib/map/billTypes";

export const dynamic = "force-dynamic";

// The same for every reader and recounted at most daily, so a browser may keep it a few minutes.
const HEADERS = { "cache-control": "public, max-age=300" };

/** A part number as the address gives it: digits only, at most 999 (a layer has about 20). */
function readPart(value: string | null): number | null | "bad" {
  if (value === null) return null;
  return /^[0-9]{1,3}$/.test(value) ? Number(value) : "bad";
}

export const GET = route.public(async function GET(request: Request, { params }: { params: Promise<{ layer: string }> }) {
  const { layer } = await params;
  if (!isLayer(layer)) return Response.json({ error: "No such layer." }, { status: 404 });
  const query = new URL(request.url).searchParams;
  const part = readPart(query.get("part"));
  if (part === "bad") return Response.json({ error: "No such part." }, { status: 404 });
  try {
    // ?type= counts the bill figures for one bill-type group (K-453); "All" keeps its key.
    const type = readBillType(query.get("type") ?? undefined);
    const key = type === "all" ? ["map-layer", layer] : ["map-layer", layer, type];
    if (part === null) {
      const data = await sharedRead(key, (client) => layerData(client, layer, type));
      return Response.json(data, { headers: HEADERS });
    }
    const data = await sharedRead([...key, "part", part], (client) => layerPart(client, layer, part, type));
    if (!data) return Response.json({ error: "No such part." }, { status: 404 });
    return Response.json(data, { headers: HEADERS });
  } catch (error) {
    console.error("map layer failed", error);
    return Response.json({ error: "The districts are not loading right now." }, { status: 503, headers: { "cache-control": "no-store" } });
  }
});
