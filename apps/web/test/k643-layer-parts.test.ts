// K-643 (decision 0655): /dashboards/layers/<layer>?part=<n> serves one part of a national district
// layer, a batch of whole maps, with the layer's part count, each part its own cache entry; with no
// part the route serves the whole layer as before. The map fetches the parts a few at a time and
// draws each as it arrives; a failed part is named and can be fetched again. The route reads the
// dashboard seed (test/dashboards-setup.ts) as kestrel_web.
import { describe, expect, it } from "vitest";
import { layerUrl } from "@/components/map/KestrelMap";
import { COPY } from "@/lib/map/copy";
import {
  EMPTY_LOAD,
  fetchParts,
  joinLoaded,
  partsDone,
  partsStatus,
  partsToFetch,
  withFailure,
  withPart,
  type LayerPart,
  type PartsLoad,
} from "@/lib/map/layerParts";
import type { LayerData } from "@/lib/map/modes";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const { GET } = await import("@/app/(public)/dashboards/layers/[layer]/route");

async function get(path: string): Promise<Response> {
  const layer = new URL(path, "https://k.test").pathname.split("/").at(-1)!;
  return (await GET(new Request(`https://k.test${path}`), { params: Promise.resolve({ layer }) })) as Response;
}

describe("GET /dashboards/layers/<layer>?part=", () => {
  for (const layer of ["lower", "upper", "congress"] as const) {
    for (const type of ["all", "bills"] as const) {
      it(`${layer}, ${type}: every part, joined in order, is the whole layer`, async () => {
        const whole = await get(layerUrl(layer, type));
        expect(whole.status).toBe(200);
        const all = (await whole.json()) as LayerData;
        const first = await get(layerUrl(layer, type, 0));
        expect(first.status).toBe(200);
        expect(first.headers.get("cache-control")).toBe("public, max-age=300");
        const p0 = (await first.json()) as LayerPart;
        expect(p0.part).toBe(0);
        expect(p0.parts).toBeGreaterThanOrEqual(1);
        expect(p0.mapCount).toBe(all.maps.length);
        let load: PartsLoad = withPart(EMPTY_LOAD, p0);
        for (let n = 1; n < p0.parts; n++) {
          const res = await get(layerUrl(layer, type, n));
          expect(res.status).toBe(200);
          load = withPart(load, (await res.json()) as LayerPart);
        }
        expect(partsDone(load)).toBe(true);
        expect(joinLoaded(load)).toEqual(all);
        expect((await get(layerUrl(layer, type, p0.parts))).status).toBe(404);
      });
    }
  }

  it("refuses a part that is not a number", async () => {
    for (const bad of ["-1", "1.5", "x", "", "1000"]) {
      expect((await get(`/dashboards/layers/lower?part=${bad}`)).status).toBe(404);
    }
    expect((await get("/dashboards/layers/zzz?part=0")).status).toBe(404);
  });

  it("writes the part into the address after the type", () => {
    expect(layerUrl("lower", "all", 0)).toBe("/dashboards/layers/lower?part=0");
    expect(layerUrl("upper", "resolutions", 3)).toBe("/dashboards/layers/upper?type=resolutions&part=3");
    expect(layerUrl("lower", "all")).toBe("/dashboards/layers/lower");
  });
});

/** A made-up part: `maps` names its maps, each with two districts. */
function part(n: number, parts: number, maps: string[], mapCount = 6): LayerPart {
  return {
    part: n,
    parts,
    mapCount,
    maps: maps.map((key) => ({ key, name: key }) as LayerData["maps"][number]),
    districts: maps.flatMap((key) => [1, 2].map((i) => ({ id: `${key}-${i}`, map: key }) as LayerData["districts"][number])),
  };
}

describe("loading a layer in parts", () => {
  const parts = [part(0, 3, ["a", "b"]), part(1, 3, ["c", "d"]), part(2, 3, ["e", "f"])];

  it("joins the parts in part order whatever order they arrive in, and takes a map only once", () => {
    let load = withPart(EMPTY_LOAD, parts[0]!);
    load = withPart(load, parts[2]!);
    expect(joinLoaded(load)!.maps.map((m) => m.key)).toEqual(["a", "b", "e", "f"]);
    expect(partsDone(load)).toBe(false);
    expect(partsToFetch(load)).toEqual([1]);
    load = withPart(load, parts[1]!);
    expect(partsDone(load)).toBe(true);
    const joined = joinLoaded(load)!;
    expect(joined.maps.map((m) => m.key)).toEqual(["a", "b", "c", "d", "e", "f"]);
    expect(joined.districts.map((d) => d.id)).toEqual(["a-1", "a-2", "b-1", "b-2", "c-1", "c-2", "d-1", "d-2", "e-1", "e-2", "f-1", "f-2"]);
    // Parts read either side of a recount could share a map: it is taken from the first.
    const overlap = withPart(withPart(EMPTY_LOAD, part(0, 2, ["a", "b"])), part(1, 2, ["b", "c"]));
    expect(joinLoaded(overlap)!.districts.map((d) => d.id)).toEqual(["a-1", "a-2", "b-1", "b-2", "c-1", "c-2"]);
    expect(joinLoaded(EMPTY_LOAD)).toBeNull();
  });

  it("says how far the load has got in plain words, and goes away when every part is in", () => {
    const words = (l: PartsLoad) => partsStatus(l, "legislatures", COPY.layerParts);
    expect(words(EMPTY_LOAD)).toBe("Loading districts.");
    expect(words(withFailure(EMPTY_LOAD, 0))).toBe("The districts did not load.");
    let load = withPart(EMPTY_LOAD, parts[0]!);
    expect(words(load)).toBe("Loading districts: 2 of 6 legislatures.");
    load = withFailure(load, 2);
    expect(words(load)).toBe("Part 3 of 3 did not load. Loading districts: 2 of 6 legislatures.");
    load = withPart(load, parts[1]!);
    expect(words(load)).toBe("Part 3 of 3 did not load. Showing districts for 4 of 6 legislatures.");
    expect(partsToFetch(load)).toEqual([]);
    // A retry that succeeds clears the failure, and the status goes away.
    load = withPart(load, parts[2]!);
    expect(load.failed).toEqual([]);
    expect(words(load)).toBeNull();
    const two = withFailure(withFailure(withPart(EMPTY_LOAD, part(0, 4, ["a"], 4)), 3), 1);
    expect(words(two)).toBe("Parts 2 and 4 of 4 did not load. Loading districts: 1 of 4 legislatures.");
  });

  it("fetches a few parts at a time, reports each as it settles, and keeps going past a failure", async () => {
    let inFlight = 0;
    let most = 0;
    const got: number[] = [];
    const failed: number[] = [];
    await fetchParts(
      [1, 2, 3, 4, 5, 6, 7],
      async (n) => {
        inFlight += 1;
        most = Math.max(most, inFlight);
        await new Promise((r) => setTimeout(r, (n % 3) * 3));
        inFlight -= 1;
        if (n === 4) throw new Error("503");
        return part(n, 8, [`m${n}`]);
      },
      (p) => got.push(p.part),
      (n) => failed.push(n),
      { atOnce: 3 },
    );
    expect(most).toBe(3);
    expect(got.sort()).toEqual([1, 2, 3, 5, 6, 7]);
    expect(failed).toEqual([4]);
  });

  it("stops when the map goes away", async () => {
    let calls = 0;
    let stop = false;
    await fetchParts(
      [1, 2, 3, 4],
      async (n) => {
        calls += 1;
        stop = true;
        return part(n, 5, ["x"]);
      },
      () => {
        throw new Error("no part after the map went away");
      },
      () => {},
      { atOnce: 1, stopped: () => stop },
    );
    expect(calls).toBe(1);
  });
});
