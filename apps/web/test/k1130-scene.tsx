// The scenes k1130-thinking.test.tsx opens (K-1130): the law comparison whose section turns into the map
// as its first states arrive, as the topic page does it, and a search whose answer takes seconds.
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { Suspense, use, useMemo, useState } from "react";
import { InPlace } from "@/components/InPlace";
import { CompareLaw } from "@/components/topics/CompareLaw";
import { TopicResultsLoading } from "@/components/topics/TopicLoading";
import { COPY } from "@/lib/topics/copy";

export const HELD = ["al", "ak", "az", "ca", "co", "ct", "de", "fl", "hi", "id", "il", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn"];
/** What the page's stand-in for the server has stored, and how it answers. */
type Api = { read: string[]; draws: number; aborted: number; taps: unknown[]; hold: boolean; slow: number };
const api = ((globalThis as unknown as { k1130?: Api }).k1130 ??= { read: [], draws: 0, aborted: 0, taps: [], hold: false, slow: 2500 });

function Law() {
  const [read, setRead] = useState<string[]>([]);
  const router = useMemo(() => ({ push: () => undefined, replace: () => undefined, refresh: () => { api.draws += 1; setRead([...api.read]); } }), []);
  const compare = <CompareLaw q="electric bicycles" name="electric bicycles" read={read} held={HELD} bare={read.length > 0} />;
  return (
    <AppRouterContext.Provider value={router as never}>
      {read.length > 0 ? <section className="section panel" id="map"><h2>Overall</h2><p style={{ height: 180 }}>Verdict</p>{compare}<div style={{ height: 500 }}>Map</div></section> : compare}
    </AppRouterContext.Provider>
  );
}

function Results({ at }: { at: string | Promise<string> }) {
  return <p id="results" data-in-place="">{typeof at === "string" ? at : use(at)}</p>;
}
function Search() {
  const [at, setAt] = useState<string | Promise<string>>("old results");
  const router = useMemo(() => ({ push: (href: string) => setAt(new Promise<string>((done) => setTimeout(() => done(`results of ${href}`), api.slow))) }), []);
  return (
    <AppRouterContext.Provider value={router as never}>
      <InPlace thinking={{ search: COPY.thinking_search, filter: COPY.thinking_filter, later: COPY.thinking_later }} />
      <a id="go" href="?q=health">Health</a>
      <Suspense fallback={<p>Skeleton</p>}><Results at={at} /></Suspense>
    </AppRouterContext.Provider>
  );
}

export function Scene({ name }: { name: string }) {
  return name === "law" ? <Law /> : name === "search" ? <Search /> : <TopicResultsLoading q="health" />;
}
