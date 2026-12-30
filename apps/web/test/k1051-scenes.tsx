// K-1051: the real components, each as one scene, for test/k1051-no-swaps.test.tsx. The test renders a
// scene on the server and the browser hydrates the same one, so what the reader's page does is what is
// measured. `window.k1051` holds what a scene's server would send next. Like the live server
// (revalidatePath), every change sends new props at once and again 100 ms later, part way through the
// motion. Only props and exports that were there before K-1051 are used, so the old code runs too.
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { Suspense, use, useMemo, useState, type ReactNode } from "react";
import { AlertBell } from "@/components/AlertBell";
import { AddBills } from "@/app/w/[ws]/lists/[id]/AddBills";
import { AddEntryForm } from "@/app/w/[ws]/lobbying/AddEntryForm";
import { InviteForm } from "@/app/w/[ws]/settings/InviteForm";
import { BillAlertSection } from "@/app/w/[ws]/settings/alerts/SectionAlerts";
import { SavedChats } from "@/components/ai/account/SavedChats";
import { BulkBar } from "@/components/BulkBar";
import { CardMenu } from "@/components/CardMenu";
import { ConfirmButton } from "@/components/ConfirmButton";
import { DiffView, type ViewNote } from "@/components/DiffView";
import { InPlace } from "@/components/InPlace";
import { BillLobbying } from "@/components/lobbying/BillLobbying";
import { MarkdownEditor } from "@/components/MarkdownEditor";
import { More } from "@/components/More";
import { OtherLegislatures } from "@/components/OtherLegislatures";
import { PickButton } from "@/components/PickButton";
import { PositionEditor } from "@/components/PositionEditor";
import { SavedViews } from "@/components/SavedViews";
import { SourceLine } from "@/components/SourceLine";
import { Unfold } from "@/components/Unfold";

type Api = { set: (v: unknown) => void; answer: unknown; wait: number; held?: Promise<void> };
const api: Api = { set: () => undefined, answer: undefined, wait: 0 };
if (typeof window !== "undefined") (window as unknown as { k1051: Api }).k1051 = api;
const later = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** A value the "server" holds: setting it renders the page now and again part way through. */
function useServer<T>(first: T): T {
  const [v, set] = useState<{ v: T }>({ v: first });
  api.set = (next) => {
    set({ v: next as T });
    setTimeout(() => set({ v: structuredClone(next) as T }), 100);
  };
  return v.v;
}

const none = async () => undefined;

function Confirm({ ask = false }: { ask?: boolean }) {
  const rows = useServer(["Pat Lee", "Alexandria Montgomery-Fitzgerald", "Sam Roe"]);
  return (
    <div className="box scroll-x">
      <table className="t stack members">
        <thead><tr><th>Member</th><th>Joined</th><th>Role</th><th className="col-act"><span className="sr-only">Actions</span></th></tr></thead>
        <tbody>
          {rows.map((name) => (
            <tr key={name}>
              <td className="cell-mid">{name}<div className="note">{name.split(" ")[0]!.toLowerCase()}@example.org</div></td>
              <td className="cell-mid" data-label="Joined">Dec 3, 2026</td>
              <td className="cell-mid">Editor</td>
              <td className="cell-mid col-act">
                <form action={none}>
                  <input type="hidden" name="userId" value={name} />
                  <ConfirmButton
                    action="Remove"
                    thing={name}
                    label={`Remove ${name}`}
                    detail={!ask ? "Their positions stay." : name === "Sam Roe" ? "No positions will be deleted. You can undo this right after." : "This is its last list and will delete 3 positions, with their notes and conditions."}
                    fields={ask ? { drop: name === "Sam Roe" ? "0" : "3" } : undefined}
                  />
                </form>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** K-1076: the bulk bar over four rows; the server says what a removal deletes `k1051.wait` ms after it is asked. */
function BulkRemove() {
  const ask = async (ids: string[]) => {
    await later(api.wait);
    return ids.length === 1 ? { detail: null, fields: { dropPositions: "0" } } : { detail: `${ids.length} selected bills are on their last list, so removing them deletes ${ids.length * 2} positions.`, fields: { dropPositions: String(ids.length * 2) } };
  };
  return (
    <div className="bulk-zone">
      <table className="t" data-bulk-table="bulk-x">
        <thead><tr><th>Pick</th><th>Bill</th></tr></thead>
        <tbody>
          {["a", "b", "c", "d"].map((id) => (
            <tr key={id}><td><input type="checkbox" name="item" value={id} form="bulk-x" data-bulk-row="" aria-label={id} /></td><td>HB {id}</td></tr>
          ))}
        </tbody>
      </table>
      <BulkBar form="bulk-x" action={none as never} ask={ask} owners={[]} grades={[]} holders={null} lists={[]} />
    </div>
  );
}

const LONG = Array.from({ length: 9 }, (_, i) => `## Part ${i + 1}\n\nWhat the text must change, in some detail.`).join("\n\n");
function Editor({ text }: { text: string }) {
  useServer(0);
  return <form><MarkdownEditor name="body" defaultValue={text} aria-label="Note" limit={2000} /></form>;
}

const same = Array.from({ length: 90 }, (_, i) => ["the", "board", "shall", "adopt", "rules", "under", "this", "section"][i % 8]).join(" ");
const HUNK = { segments: [["=", "The board "], ["-", "may"], ["+", "must"], ["=", ` act. ${same} and after that the words go on.`], ["+", " It takes effect on July 1."]], old_at: [2, 30], new_at: [2, 31] };
const note = (id: string, body: string, over: Partial<ViewNote> = {}): ViewNote => ({ id, versionId: "b", page: 2, line: 31, quote: null, body, authorName: "Ann Lee", createdAt: "2026-11-03T12:00:00Z", canDelete: true, ...over });
export const NOTES = [note("n1", "Ask the sponsor about the date."), note("n2", "The agency wants *may* kept.\n\nCheck with counsel.")];
function Diff({ first }: { first: ViewNote[] }) {
  const list = useServer(first);
  return (
    <DiffView
      from={{ id: "a", label: "Original Bill" }}
      to={{ id: "b", label: "Substitute Bill" }}
      hunks={[HUNK as never]}
      wordsAdded={8}
      wordsRemoved={1}
      notes={{
        list,
        canEdit: true,
        add: async (_p, f) => { api.set([...list, note("n9", String(f.get("body")))]); return { saved: Date.now() }; },
        remove: (async (f: FormData) => {
          // `k1051.held`, a promise the test settles, holds the answer for as long as the test needs.
          await (api.held ?? later(api.wait));
          if (api.answer === "refuse") return { ok: false, message: "Your role does not allow this change." };
          api.set(list.filter((n) => n.id !== f.get("id")));
          return undefined;
        }) as never,
      }}
    />
  );
}

function Position() {
  useServer(0);
  // Where the site draws it: a card in the workspace bill page's aside.
  return (
    <div className="ws-bill"><aside className="aside cards"><div className="ws-bill-card">
    <PositionEditor
      p={{ grade: "support", reason: null, condition: null, draftId: null, tags: [], notes: null, clientId: null, clientName: null, lists: [], setAt: null, setByName: null, reviewDue: false } as never}
      label="Position on HB 1110"
      drafts={[{ id: "d1", title: "Amend section 4" }]}
      save={async (_p, f) => { (window as unknown as { sent: unknown }).sent = [...f.keys()]; return { ok: true, message: "Saved." } as never; }}
      markReviewed={null}
    />
    </div></aside></div>
  );
}

function Entry() {
  useServer(0);
  return (
    <AddEntryForm
      action={async (_p, f) => { (window as unknown as { sent: unknown }).sent = [...f.keys()]; return { ok: true, at: Date.now() }; }}
      lobbyists={[{ value: "l1", label: "Dana Ortiz" }]}
      lobbyistId="l1"
      clients={[{ value: "c1", label: "Acme Health" }]}
      jurisdictions={[{ value: "j1", label: "Washington" }]}
      defaultJurisdiction="j1"
      expenseKinds={[{ value: "travel", label: "Travel" }, { value: "entertainment", label: "Entertainment" }]}
      defaultDate="2026-12-24"
    />
  );
}

function Invite({ clients }: { clients: { id: string; name: string }[] }) {
  useServer(0);
  return <InviteForm action={async () => (api.answer ?? { sent: [], failed: [] }) as never} clients={clients} allowGuest />;
}

const BULK = { added: ["HB 1110", "SB 5001"], already: ["HB 1002"], unresolved: ["HB 9999"], overLimit: [], duplicate: ["HB 1110"] };
function Bulk({ limit = false }: { limit?: boolean }) {
  useServer(0);
  const [n, setN] = useState(0);
  return (
    <AddBills
      slug="acme"
      viewer={null}
      jurisdictions={[{ id: "j1", name: "Washington" }]}
      action={async () => { setN(n + 1); return n === 0 ? { ...BULK, overLimit: limit ? ["HB 1200"] : [] } : { ...BULK, already: [], unresolved: [], duplicate: [], overLimit: [] }; }}
    />
  );
}

const view = (id: string, name: string) => ({ id, name, query: `q=${id}`, shared: false, mine: true, maker: null, updatedAt: "2026-12-01T00:00:00Z" });
export const VIEWS = { none: [], two: [view("v1", "Support, mine"), view("v2", "Hearings this week")], three: [view("v1", "Support, mine"), view("v3", "Awaiting review"), view("v2", "Hearings this week")] };
function Views({ first }: { first: { views: unknown; current: string } }) {
  const s = useServer(first);
  return <SavedViews base="/w/acme" current={s.current} views={s.views as never} canEdit canManage saveAction={none} slug="acme" back="/w/acme" open />;
}

export const LOBBY = {
  place: "wa", placeName: "Washington", adapter: "wa_pdc", total: 3, page: 1, size: 25, readAt: "2026-12-20T00:00:00Z", version: "1",
  orgs: ["Acme Health", "Beta Insurance", "Washington Association of Counties"].map((name, i) => ({ orgId: `o${i}`, name, first: "2026-01-01", last: "2026-03-01", filingCount: 1, filings: [{ key: `f${i}`, filer: "Dana Ortiz", url: "https://example.org/f", start: "2026-01-01" }] })),
};
function Lobbying() {
  useServer(0);
  return <BillLobbying billId="00000000-0000-4000-8000-000000000001" abbr="wa" />;
}

/** A part that unfolds, folds, and is asked for again, as the topic alert editor is. */
function Unfolds() {
  const s = useServer<"none" | "open" | "closing">("none");
  return s === "none" ? null : (
    <Unfold closing={s === "closing"} onClosed={() => api.set("none")}>
      <p style={{ height: 120, margin: 0 }}>What it holds.</p>
    </Unfold>
  );
}

/** Every fold that showed the browser's triangle, each where the site draws it, closed and open. */
function Arrows() {
  const all: [string, string, string, string][] = [
    ["", "saved-view-edit", "", "Edit"],
    ["alert-rows", "alert-details", "", "Choose what to send"],
    ["", "follow-alert-box", "", "Following, alert off"],
    ["", "mt-4", "", "Full roll call (49)"],
    ["", "mt-2", "note embed-toggle", "Embed this box on your site"],
    ["t hearings", "agenda-more", "", "Show all 12 bills"],
    ["", "topic-others", "", "11 legislatures have no bills on this topic"],
    ["topic-saved", "saved-views", "", "Saved views (2)"],
    ["", "vote-tiles", "", "Tile map, one tile per district"],
    ["", "ask-ai-details", "", "Details"],
    ["ac-preview", "", "", "Where does the data come from, and how current is it, for every legislature?"],
    ["ws-bill|aside", "pos-fold", "", "Edit position"],
  ];
  return all.flatMap(([place, d, s, words]) =>
    [false, true].map((open) => {
      const fold = <details className={d} open={open}><summary className={s}>{words}</summary><p className="m-0">What it holds.</p></details>;
      return <div key={words + open} style={{ marginBottom: 12 }}>{place.split("|").reduceRight<ReactNode>((inner, c) => (c ? <div className={c}>{inner}</div> : inner), fold)}</div>;
    }),
  );
}

const state = (abbr: string, name: string, n: number) => ({ abbr, name, title: name, kind: "state", sessionName: null, computedAt: null, timeZone: "America/New_York", notCurrent: [], reasons: {}, chambers: [], makeup: null, representation: {}, senators: [], billTypes: [], sources: [], figures: { introduced: { value: 100, bills: 100 }, acted_7d: { value: n, bills: n } } });
export const STATES = { busy: [state("oh", "Ohio", 12), state("mi", "Michigan", 30), state("ny", "New York", 44)], idle: [state("oh", "Ohio", 0), state("mi", "Michigan", 30), state("ny", "New York", 44)] };
function Others({ first }: { first: unknown }) {
  return <OtherLegislatures states={useServer(first) as never} congress={null} />;
}

const at = (d: number) => `2026-12-${String(d).padStart(2, "0")}T12:00:00Z`;
export function Folds() {
  return (
    <>
      <div id="fold-sources"><SourceLine sources={["wa_sws", "openstates_wa", "wa_pdc", "congress_gov"].map((adapter, i) => ({ adapter, asOf: at(10 + i) }))} /></div>
      <p id="under-sources">Under the sources.</p>
      <details className="bill-fold" id="fold-filters">
        <summary>Filters</summary>
        <div className="filter-fields">{["Status", "Topic", "Sponsor", "Session"].map((x) => <div className="field" key={x}><label>{x} <input type="text" /></label></div>)}</div>
      </details>
      <p id="under-filters">Under the filters.</p>
      <div id="fold-more"><More label="Show all 12 actions"><ul>{Array.from({ length: 12 }, (_, i) => <li key={i} id={`action-${i}`}><a href="#x">Action {i + 1}, a phrase to find</a></li>)}</ul></More></div>
      <p id="under-more">Under the list.</p>
    </>
  );
}

/** The real alert form of Your alerts: ticking a list's box opens its choices below (K-1046). */
const AlertBox = () => (
  <BillAlertSection
    rows={[{ id: "a", name: "Water", heading: "Water", setting: { on: false, types: ["stage.changed"], channels: ["email"] } }]}
    freePlan={false}
    save={async () => ({ ok: true, message: "" })}
  />
);

/** K-1067: a button at the end of a head whose card floats. */
function Card() {
  return (
    <div className="section-head k-head">
      <h2>1,204 bills in 31 legislatures</h2>
      <CardMenu className="topic-filter-card" label="Years and chamber">
        <div className="topic-filter-row"><a href="#years">2027-2028</a><button type="button">House</button></div>
      </CardMenu>
    </div>
  );
}

/** K-1067: a page whose choices load it again; the next content arrives 600 ms after the router is asked. */
function Results({ at }: { at: Promise<string> | string }) {
  return <p id="results" data-in-place="">{typeof at === "string" ? at : use(at)}</p>;
}
function Reload() {
  const [at, setAt] = useState<Promise<string> | string>("All legislators");
  const go = useMemo(() => ({ ...router, push: (href: string, o?: { scroll?: boolean }) => {
    api.answer = { href, scroll: o?.scroll };
    setAt(later(600).then(() => href));
  } }), []);
  return (
    <AppRouterContext.Provider value={go as never}>
      <InPlace />
      <nav><a id="choice" href="?person=2">Ana Ruiz</a> <a id="jump" href="#below">Below</a></nav>
      <Suspense fallback={<p id="results">Skeleton</p>}><Results at={at} /></Suspense>
      <nav className="pager"><a id="older" href="?before=9">Older activity</a></nav>
    </AppRouterContext.Provider>
  );
}

/** A public page's Track menu: the names come after the press, `k1051.wait` ms later (K-1076). */
function PickMenu() {
  const [names, setNames] = useState<string[] | null>(null);
  const [failed, setFailed] = useState(false);
  const load = () => {
    setFailed(false);
    void later(api.wait).then(() => (api.answer === "fail" ? setFailed(true) : setNames(["Client A bills", "Main", "Watchlist"])));
  };
  const items = [0, 1, 2].map((i) => ({ key: String(i), label: names?.[i] ?? "List", checked: i === 1 }));
  return (
    <div className="box">
      <PickButton idle="Track" active="Tracking" stop="Stop tracking" what="HB 1" groups={[{ heading: names ? "Firm" : "Workspace", items }]} waiting={names ? undefined : { failed, load }} onToggle={async () => ({ ok: true, message: "" })} />
    </div>
  );
}

/** The bell with nothing cached: its list comes `k1051.wait` ms after it is asked for (K-1079). */
function Bell() {
  if (typeof window !== "undefined") {
    const item = { id: "1", workspace: "Firm", slug: "firm", billId: "b1", identifier: "HB 1", text: "Passed the House", title: "Water", on: "2026-12-01", read: false };
    window.fetch = async () => {
      // The bell reads ahead once the page is idle: that read is still on its way when it is pressed.
      while (api.answer === undefined) await later(10);
      await later(api.wait);
      return api.answer === "fail" ? new Response("", { status: 500 }) : Response.json({ items: [item, { ...item, id: "2", identifier: "HB 2" }], unread: 2 });
    };
  }
  return <div className="box"><AlertBell unread={2} user="reader" /></div>;
}

export const SCENES: Record<string, () => ReactNode> = {
  confirm: () => <Confirm />,
  ask: () => <Confirm ask />,
  "bulk-remove": () => <BulkRemove />,
  "pick-menu": () => <PickMenu />,
  bell: () => <Bell />,
  chats: () => <SavedChats count={4} />,
  editor: () => <Editor text={LONG} />,
  short: () => <Editor text={"One\n\nTwo\n\nThree\n\nFour\n\nFive\n\nSix\n\nSeven\n\nEight"} />,
  diff: () => <Diff first={NOTES} />,
  "diff-none": () => <Diff first={[]} />,
  position: () => <Position />,
  entry: () => <Entry />,
  invite: () => <Invite clients={[{ id: "c1", name: "Acme Health" }]} />,
  "invite-none": () => <Invite clients={[]} />,
  bulk: () => <Bulk />,
  "bulk-limit": () => <Bulk limit />,
  views: () => <Views first={{ views: VIEWS.two, current: "q=x" }} />,
  "views-none": () => <Views first={{ views: VIEWS.none, current: "" }} />,
  lobbying: () => <Lobbying />,
  unfold: () => <Unfolds />,
  arrows: () => <Arrows />,
  others: () => <Others first={STATES.busy} />,
  folds: () => <Folds />,
  alertbox: () => <AlertBox />,
  card: () => <Card />,
  reload: () => <Reload />,
};

const router = { push: () => undefined, replace: () => undefined, refresh: () => undefined, prefetch: () => undefined, back: () => undefined, forward: () => undefined };
export function Scene({ name }: { name: string }) {
  const Part = SCENES[name]!;
  return (
    <AppRouterContext.Provider value={router as never}>
      <Part />
    </AppRouterContext.Provider>
  );
}
