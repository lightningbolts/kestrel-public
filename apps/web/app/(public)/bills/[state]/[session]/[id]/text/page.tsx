// The bill text page (decisions 0056 and 0058): the full text of one version, and what changed
// between two versions. It has its own address so the bill page stays short; the bill page lists
// the versions and links here. An aside lists the bill's versions in order with the steps between
// them, and picks both the version to read and the step to compare (K-84, decision 0099).
import type { Metadata } from "next";
import Link from "next/link";
import { notFound, permanentRedirect } from "next/navigation";
import * as route from "@/lib/route";
import { legislatureName } from "@/lib/congress";
import { billTermRedirect, loadBill, loadBillFiscal, loadBillText, loadTextFinal } from "@/lib/data/pageLoads";
import { fiscalEmpty } from "@/lib/data/fiscalNotes";
import { FiscalNotes, showsFiscal } from "@/components/FiscalNotes";
import { BillText, billPageTitle } from "@/components/BillText";
import { plainSummaries } from "@/components/PlainSummary";
import { VersionDiff } from "@/components/VersionDiff";
import { VersionPath } from "@/components/VersionPath";
import { PageShell } from "@/components/PageShell";
import { ShareButton } from "@/lib/workspace-slots/client";
import { waitingVersion } from "@/lib/data/versions";
import { billTextAdapter, sourceName } from "@/lib/sources";
import { AskAiSection, previousWithText } from "@/lib/workspace-slots/server";

export const dynamic = "force-dynamic";

type Params = { state: string; session: string; id: string };

const UUID = /^[0-9a-f-]{36}$/i;

function idParam(v: string | string[] | undefined): string | null {
  return typeof v === "string" && UUID.test(v) ? v : null;
}

export async function generateMetadata({ params }: { params: Promise<Params> }): Promise<Metadata> {
  const { state, session, id } = await params;
  const shared = await loadBill(state, session, id);
  if (!shared) return { title: "Bill not found" };
  const { bill } = shared;
  return {
    title: billPageTitle(bill.identifier, bill.shortTitle ?? bill.title, "Text of ", 120),
    description: `The full text of ${bill.identifier} (${bill.jurisdictionName} ${bill.sessionName}), and what changed between its versions.`,
  };
}

export default route.public(async function BillTextPage({
  params,
  searchParams,
}: {
  params: Promise<Params>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const [{ state, session, id }, query] = await Promise.all([params, searchParams]);
  const shared = await loadBill(state, session, id);
  if (!shared) {
    // A year's address of a bill now kept under its two-year term (decision 0401).
    const moved = await billTermRedirect(state, session, id, "/text", query);
    if (moved) permanentRedirect(moved);
    notFound();
  }
  const { bill, key } = shared;
  const picked = { version: idParam(query.version), from: idParam(query.from), to: idParam(query.to) };
  const [textData, fiscal] = await Promise.all([
    loadBillText(bill.id, picked.version, picked.from, picked.to),
    loadBillFiscal(bill.id),
  ]);
  // The fiscal notes on the version being read (spec section 18).
  const shownFiscal = textData.shown ? fiscal.packages.filter((p) => p.versionId === textData.shown?.id) : [];
  // Only a note on another stored version is one the reader can reach by switching versions; a
  // proposed substitute's note is on the bill, not a version (decision 0138).
  const otherVersionFiscal = fiscal.packages.some((p) => p.versionId !== null && p.versionId !== textData.shown?.id);
  const billHref = `/bills/${bill.abbr}/${key.session}/${id}`;
  const here = `${billHref}/text`;
  // The list of versions and steps needs two versions with text; with fewer the page is one column.
  const hasPath = textData.versions.filter((v) => v.hasText).length > 1;
  // A version with no text yet that the reader picked, or else the newest one: the page asks the
  // worker to fetch it ahead of the backlog (decision 0221).
  const fetching = waitingVersion(textData.versions, picked.version);
  // Decided here, before the wait is drawn (decision 0392): a site Kestrel does not fetch, or a
  // fetch that failed for good, gets its final line and the official link, and nothing is asked.
  const final = fetching ? await loadTextFinal(bill.id, fetching.id) : null;
  // The Ask AI panel (K-701, decision 0682) under the shown version's summary. "What changed"
  // compares the pair the reader picked in What changed, else the version before the shown one.
  const shown = textData.shown;
  const askEarlier = shown ? previousWithText(textData.versions, shown) : null;
  const askCompare = textData.pair
    ? { version: textData.pair[1], earlier: textData.pair[0] }
    : shown && askEarlier
      ? { version: shown, earlier: askEarlier }
      : null;
  const askAi = shown ? (
    <AskAiSection
      className=""
      level={3}
      subject={{
        kind: "bill_version",
        version: shown,
        compare: askCompare,
        textSource: sourceName(billTextAdapter(bill.abbr)),
        votesHref: `${billHref}#votes`,
      }}
      timeZone={bill.timeZone}
    />
  ) : null;
  const textSection = (
    <section id="text">
      <h2>Bill text</h2>
      <BillText
        versions={textData.versions}
        version={textData.shown}
        text={textData.text}
        timeZone={bill.timeZone}
        summary={textData.shown ? plainSummaries(textData.summaries).get(textData.shown.id) ?? null : null}
        fetching={fetching}
        final={final}
        bill={bill.identifier}
        state={bill.jurisdictionName}
        abbr={bill.abbr}
        compareHref={here}
        afterSummary={askAi}
      />
    </section>
  );
  const fiscalSection =
    textData.shown && showsFiscal(bill.abbr, fiscal.packages) ? (
      <section className="section band-main" id="fiscal">
        <h2>Fiscal note</h2>
        <FiscalNotes
          packages={shownFiscal}
          timeZone={bill.timeZone}
          empty={
            otherVersionFiscal
              ? "No fiscal note on this version. Other versions of this bill have fiscal notes."
              : fiscal.packages.length > 0
                ? "No fiscal note on this version."
                : fiscalEmpty(bill.abbr, bill.jurisdictionName, fiscal.read)
          }
          fallback={fiscal.read}
        />
      </section>
    ) : null;
  const diffPanel = (
    <VersionDiff
      href={here}
      versions={textData.versions}
      pair={textData.pair}
      diff={textData.diff}
      summaries={textData.summaries}
      queued={false}
      ask
      keep={{ version: picked.version }}
      stored={textData.steps}
      timeZone={bill.timeZone}
      abbr={bill.abbr}
    />
  );
  // With a rail of versions, "What changed" gets its own copy of the rail beside it on a wide
  // screen, stuck under the header while the reader scrolls the changes, so another step is one
  // click away from anywhere in the comparison (K-719, decision 0698). Its step links update the
  // comparison in place. Where the columns stack, the toolbar's step pager does that job instead.
  const diffSection =
    textData.versions.length > 1 ? (
      hasPath ? (
        <section className="section" id="diff">
          <div className="aside-layout path-layout">
            <div>
              <h2>What changed</h2>
              {diffPanel}
            </div>
            <aside className="aside path-aside diff-aside" aria-labelledby="versions-diff-h">
              <h3 id="versions-diff-h">Versions</h3>
              <VersionPath
                href={here}
                versions={textData.versions}
                shown={textData.shown}
                pair={textData.pair}
                steps={textData.steps}
                keep={picked}
                inPlace
              />
            </aside>
          </div>
        </section>
      ) : (
        <section className="section band-main" id="diff">
          <h2>What changed</h2>
          {diffPanel}
        </section>
      )
    ) : null;
  const versionsAside = hasPath ? (
    <aside className="aside path-aside" aria-labelledby="versions-h">
      <h3 id="versions-h">Versions</h3>
      <VersionPath
        href={here}
        versions={textData.versions}
        shown={textData.shown}
        pair={textData.pair}
        steps={textData.steps}
        keep={picked}
      />
    </aside>
  ) : null;
  // One section keeps its page as it is; two or more stack as bands (decision 0636).
  const manySections = 1 + (fiscalSection ? 1 : 0) + (diffSection ? 1 : 0) > 1;
  return (
    <PageShell
      subjectId={bill.id}
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href={`/dashboards/${bill.abbr}`}>{legislatureName({ abbr: bill.abbr, name: bill.jurisdictionName })}</Link> /{" "}
          <Link href={`/bills?state=${bill.abbr}`}>Bills</Link> / <Link href={billHref}>{bill.identifier}</Link> / Text
        </>
      }
      eyebrow={[<span key="no" className="bill-no">{bill.identifier}</span>, bill.sessionName]}
      title={<span className="bill-title-clamp">{bill.shortTitle ?? bill.title}</span>}
      actions={
        <ShareButton
          target={{
            type: "bill_text",
            id: bill.id,
            url: here,
            title: bill.shortTitle ?? bill.title,
            identifier: bill.identifier,
            jurisdiction: legislatureName({ abbr: bill.abbr, name: bill.jurisdictionName }),
          }}
        />
      }
    >
      {manySections ? (
        <div className="bill-area text-page bands">
          {hasPath ? (
            <div className="aside-layout path-layout">
              {textSection}
              {versionsAside}
            </div>
          ) : (
            textSection
          )}
          {fiscalSection}
          {diffSection}
        </div>
      ) : (
        <div className={hasPath ? "bill-area text-page aside-layout path-layout" : "bill-area text-page"}>
          {textSection}
          {versionsAside}
        </div>
      )}
    </PageShell>
  );
});
