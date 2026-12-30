// One executive order (K-60, decision 0071): its status, dates, notes, full text, and a link to the
// official copy. The text is the one Kestrel read from the source's own file; an order whose file
// has no text layer, or whose text has not been read yet, says so and links the official copy.
import { distinctStatus } from "@/lib/orderStatus";
import Link from "next/link";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { OutLink } from "@/components/OutLink";
import { safeExternalUrl } from "@/lib/url";
import { sharedRead } from "@/lib/cache";
import { FollowButton } from "@/lib/workspace-slots/client";
import { ShareButton } from "@/lib/workspace-slots/client";
import { followProps } from "@/lib/workspace-slots/server";
import { PageShell } from "@/components/PageShell";
import { SourceLine } from "@/components/SourceLine";
import { issuerWord, orderDetail, statusLabel } from "@/lib/data/orders";
import { formatDate } from "@/lib/format";
import { withQuery } from "@/lib/paging";
import { placeLabel } from "@/lib/congress";
import { orderNumberParam } from "@/lib/params";
import { knownLegislature } from "@/lib/data/known";

export const dynamic = "force-dynamic";

type Params = { state: string; number: string };

/**
 * The order, or null for a 404. The legislature and the number are checked before they reach SQL
 * or a cache key (K-413): an unknown legislature or a number no source writes is a 404 with no
 * read, and a miss is not cached.
 */
async function load({ state, number }: Params) {
  const n = orderNumberParam(number);
  const abbr = n ? await knownLegislature(state) : null;
  if (!abbr || !n) return null;
  return sharedRead(["executive-order", abbr, n], (client) => orderDetail(client, abbr, n));
}

export async function generateMetadata({ params }: { params: Promise<Params> }) {
  const o = await load(await params);
  if (!o) return { title: "Executive order not found" };
  const who = o.kind === "federal" ? "Executive Order" : `${o.jurisdictionName} Executive Order`;
  return { title: `${who} ${o.number}`, description: o.title };
}

export default route.public(async function ExecutiveOrderPage({ params }: { params: Promise<Params> }) {
  const o = await load(await params);
  if (!o) notFound();
  const listHref = withQuery("/executive-orders", {}, { j: o.abbr });
  const issuer = o.kind === "federal" ? "the President" : o.abbr === "dc" ? "the Mayor of the District of Columbia" : `the Governor of ${o.jurisdictionName}`;
  const paragraphs = (o.fullText ?? "").split(/\n{2,}/).filter((p) => p.trim());
  const follow = await followProps({ kind: "orders", target: o.abbr }, `/executive-orders/${o.abbr}/${encodeURIComponent(o.number)}`);
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/executive-orders">Executive orders</Link> /{" "}
          <Link href={listHref}>{o.kind === "federal" ? "The President" : placeLabel({ abbr: o.abbr, kind: o.kind, name: o.jurisdictionName })}</Link> /{" "}
          Executive Order {o.number}
        </>
      }
      eyebrow={`Executive Order ${o.number}`}
      title={o.title}
      actions={
        <>
          <FollowButton small {...follow} name={o.kind === "federal" ? "the President's orders" : `${o.jurisdictionName} executive orders`} />
          <ShareButton
            small
            target={{
              type: "executive_order",
              id: `${o.abbr}/${o.number}`,
              url: `/executive-orders/${o.abbr}/${encodeURIComponent(o.number)}`,
              title: o.title,
              identifier: `Executive Order ${o.number}`,
              jurisdiction: o.kind === "federal" ? "United States" : o.jurisdictionName,
            }}
          />
        </>
      }
      meta={
        <>
          Signed {formatDate(o.signedOn)} by {o.issuedBy ?? issuer}.
        </>
      }
    >
      {/* The dashboards' look, from the State board (K-378, decision 0449), in the detail page's
          alternating bands (decision 0636). */}
      <div className="dash bands">
      <section aria-labelledby="eo-facts">
        <h2 id="eo-facts" className="sr-only">
          About this order
        </h2>
        <dl className="facts eo-facts">
          <dt>Status</dt>
          <dd>
            {statusLabel(o.status)}
            {o.sourceStatus && distinctStatus(statusLabel(o.status), o.sourceStatus) ? (
              <span className="note"> ({o.sourceStatus}, as the source lists it)</span>
            ) : null}
          </dd>
          <dt>Signed</dt>
          <dd>{formatDate(o.signedOn)}</dd>
          {o.publishedOn ? (
            <>
              <dt>Published</dt>
              <dd>
                {formatDate(o.publishedOn)}
                {o.citation ? <span className="note"> ({o.citation})</span> : null}
              </dd>
            </>
          ) : null}
          <dt>Issued by</dt>
          <dd>{o.issuedBy ?? issuerWord(o.kind)}</dd>
          <dt>Official copy</dt>
          <dd>
            <OutLink href={o.sourceUrl}>
              {o.kind === "federal" ? "Federal Register" : o.abbr === "dc" ? "Mayor's office" : "Governor's office"}
            </OutLink>
          </dd>
        </dl>
        {o.notes ? (
          <div>
            <h3>Notes from the source</h3>
            <p className="pre">{o.notes}</p>
          </div>
        ) : null}
        <SourceLine sources={[o]} timeZone={o.timezone} />
      </section>

      <section className="section" aria-labelledby="eo-text">
        <h2 id="eo-text">Text</h2>
        {paragraphs.length > 0 ? (
          <div className="bill-body eo-text">
            {paragraphs.map((p, i) => (
              <p key={i}>{p}</p>
            ))}
          </div>
        ) : (
          <p className="empty">
            {o.textUrl ? "Full text is not available on Kestrel for this order." : "No text is published by the source for this order."}
            {safeExternalUrl(o.sourceUrl) ? (
              <>
                {" "}
                <OutLink href={o.sourceUrl}>Read the official copy</OutLink>.
              </>
            ) : null}
          </p>
        )}
        {paragraphs.length > 0 ? (
          <p className="source">
            Text as read from{" "}
            <OutLink href={safeExternalUrl(o.textUrl) ?? o.sourceUrl} fallback="the official copy">
              the official copy
            </OutLink>
            . The official copy governs.
          </p>
        ) : null}
        {paragraphs.length > 0 ? <SourceLine sources={[{ adapter: o.adapter, asOf: o.textFetchedAt }]} timeZone={o.timezone} /> : null}
      </section>
      </div>
    </PageShell>
  );
});
