// The national map's Districts view loads a layer in parts (K-643, decision 0655): part 0 first,
// which gives the part count, then the rest a few at a time. Each part's districts are drawn as it
// arrives; a part that fails is named and can be fetched again on its own, and the parts already
// in stay on the map.
import type { LayerData } from "./modes";

/** One part as /dashboards/layers/<layer>?part=<n> returns it. */
export type LayerPart = LayerData & { part: number; parts: number; mapCount: number };

/** A layer's load so far. `parts` is null until part 0 has arrived. */
export type PartsLoad = {
  parts: number | null;
  mapCount: number;
  got: Partial<Record<number, LayerPart>>;
  failed: number[];
};

export const EMPTY_LOAD: PartsLoad = { parts: null, mapCount: 0, got: {}, failed: [] };

/** How many parts are fetched at once after part 0. */
export const PARTS_AT_ONCE = 3;

/** Whether every part is in. */
export function partsDone(load: PartsLoad): boolean {
  return load.parts !== null && Object.keys(load.got).length >= load.parts;
}

/** The parts in so far, joined in part order, so that once every part is in it is the whole
 * layer exactly. A map or district already taken from an earlier part is not taken twice (the
 * parts are counted again at most daily, so two parts read either side of a count could share a
 * map). Null before any part has arrived. */
export function joinLoaded(load: PartsLoad): LayerData | null {
  const parts = Object.keys(load.got)
    .map(Number)
    .sort((a, b) => a - b)
    .map((n) => load.got[n]!);
  if (parts.length === 0) return null;
  const seen = new Set<string>();
  const out: LayerData = { maps: [], districts: [] };
  for (const p of parts) {
    // A map comes whole from the first part that has it, with its districts.
    const fresh = new Set(p.maps.map((m) => m.key).filter((k) => !seen.has(k)));
    out.maps.push(...p.maps.filter((m) => fresh.has(m.key)));
    out.districts.push(...p.districts.filter((d) => fresh.has(d.map)));
    for (const k of fresh) seen.add(k);
  }
  return out;
}

/** How many of the layer's maps are in. */
export function mapsLoaded(load: PartsLoad): number {
  return Object.values(load.got).reduce((n, p) => n + (p?.maps.length ?? 0), 0);
}

/** A part's load result folded into the load. */
export function withPart(load: PartsLoad, part: LayerPart): PartsLoad {
  return {
    parts: load.parts ?? part.parts,
    mapCount: load.mapCount || part.mapCount,
    got: { ...load.got, [part.part]: part },
    failed: load.failed.filter((n) => n !== part.part),
  };
}

export function withFailure(load: PartsLoad, part: number): PartsLoad {
  return load.failed.includes(part) ? load : { ...load, failed: [...load.failed, part].sort((a, b) => a - b) };
}

/** The parts still to fetch after part 0: every part not in and not failed. */
export function partsToFetch(load: PartsLoad): number[] {
  if (load.parts === null) return [];
  const out: number[] = [];
  for (let n = 0; n < load.parts; n++) if (!load.got[n] && !load.failed.includes(n)) out.push(n);
  return out;
}

/**
 * Fetch `parts` with at most `atOnce` requests in flight. Each result goes to `onPart` and each
 * failure to `onFail` as it happens; the promise settles when every part has done one or the
 * other, or as soon as `stopped()` is true.
 */
export async function fetchParts(
  parts: readonly number[],
  fetchPart: (n: number) => Promise<LayerPart>,
  onPart: (p: LayerPart) => void,
  onFail: (n: number, error: unknown) => void,
  { atOnce = PARTS_AT_ONCE, stopped = () => false }: { atOnce?: number; stopped?: () => boolean } = {},
): Promise<void> {
  const queue = [...parts];
  const worker = async () => {
    for (let n = queue.shift(); n !== undefined && !stopped(); n = queue.shift()) {
      try {
        const p = await fetchPart(n);
        if (!stopped()) onPart(p);
      } catch (error) {
        if (!stopped()) onFail(n, error);
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(atOnce, queue.length) }, worker));
}

/** The status line's words while a layer loads, or null once every part is in. `noun` names the
 * layer's maps ("legislatures"). */
export function partsStatus(load: PartsLoad, noun: string, copy: PartsCopy): string | null {
  if (partsDone(load)) return null;
  if (load.parts === null) return load.failed.includes(0) ? copy.failedFirst : copy.loading;
  const pending = partsToFetch(load).length > 0;
  const count = (pending ? copy.progress : copy.shown)
    .replace("{n}", String(mapsLoaded(load)))
    .replace("{total}", String(load.mapCount))
    .replace("{noun}", noun);
  if (load.failed.length === 0) return count;
  const failed = copy.failedParts
    .replace("{s}", load.failed.length === 1 ? "" : "s")
    .replace("{parts}", listParts(load.failed))
    .replace("{total}", String(load.parts));
  return `${failed} ${count}`;
}

export type PartsCopy = { loading: string; progress: string; shown: string; failedFirst: string; failedParts: string };

/** "3", "3 and 7", "3, 7, and 9" (parts counted from 1 for the reader). */
function listParts(parts: readonly number[]): string {
  const words = parts.map((n) => String(n + 1));
  if (words.length <= 2) return words.join(" and ");
  return `${words.slice(0, -1).join(", ")}, and ${words.at(-1)}`;
}
