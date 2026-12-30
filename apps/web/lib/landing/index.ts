// The dated examples on the home page and the organization page (decision 0857). Each file is a
// snapshot of real rows read from the production database on Dec 22, 2026: the bill, its votes, and
// its versions are final, so they do not go stale, and the panel that shows one says its date. What
// changes daily (hearings, this week's actions, recent votes) is still read live.
import linksJson from "./links-sb-6228.json";
import sectionJson from "./section-sb-6228.json";
import senateJson from "./senate-sb-6228.json";
import versionsJson from "./versions-sb-6228.json";
import yearJson from "./year-2026.json";
import type { BaseSection, PrintedLine } from "@/lib/amend/language";

/** One legislature in the 2026 map. Puerto Rico and Congress have no shape: they are only counted. */
export type YearState = {
  key: string;
  name: string;
  /** Bills with at least one action in 2026, and bills enacted. */
  bills: number;
  enacted: number;
  /** Actions in each of the year's 52 weeks, from the week of Dec 29, 2025. */
  weeks: number[];
  law?: { bill: string; href: string; title: string };
  center?: number[];
  path?: string;
};

export const YEAR_2026: { weeks: number[]; states: YearState[] } = yearJson;

export type LinkNode = {
  kind: "bill" | "person" | "statute" | "committee";
  label: string;
  sub: string;
  href: string;
  at: number[];
  party?: string;
};
export type LinkEdge = { from: number; to: number; kind: string; label: string };
/** SB 6228's connections, two steps out. Node 0 is the bill; nodes 1 to 7 are its own links. */
export const LINKS = linksJson as { nodes: LinkNode[]; edges: LinkEdge[] };

/** The Senate's final passage of SB 6228, Mar 12, 2026: 26 to 23. In seat order around the arc. */
export type SenateSeat = { name: string; district: string; party: string; vote: string; call: number; x: number; y: number };
export const SENATE: SenateSeat[] = senateJson;

/** SB 6228 section 3 as passed, for the amendment editor. */
export const SECTION = sectionJson as { section: BaseSection; lines: PrintedLine[]; edited: string };

export type VersionSide = { side: string; label: string; text: string[][] };
export const VERSIONS: { change: number; place: string; sides: VersionSide[] }[] = versionsJson;

const BILL = "/bills/wa/2025-2026/sb-6228";
/** The records the examples link to. */
export const EXAMPLE = {
  bill: BILL,
  bills: "/bills/wa/2025-2026",
  versions: ["01a20281-ddaa-7226-8922-1117499b36b1", "01a20281-de6a-70db-942d-839135975002", "01a20281-df28-71e4-aec5-76c84b4bf1f4"],
  graph: "/connections?kind=bill&id=01a20281-d9f1-7483-8d02-e93a232b7450",
  frame: "/people/01a20161-484e-73da-a2c0-5f514d635ac8",
  dhingra: "/people/01a20160-e966-7a56-8ddf-2d4546958dc0",
  hasegawa: "/people/01a2015f-9a14-77a5-9bfd-9383ffc7541a",
  session: "01a1ffa3-233b-7287-9bbd-afe828578933",
} as const;
