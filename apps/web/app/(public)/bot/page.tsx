// The crawler's info page (AGENTS.md rules 12 and 13). Every live fetch sends
// Kestrel/<version> (+https://<KESTREL_BOT_DOMAIN>/bot; <SCRAPER_CONTACT_EMAIL>), and this is that /bot.
import * as route from "@/lib/route";
import { PageShell } from "@/components/PageShell";
import { PAGE_WIDTHS } from "@/lib/page-widths";

// Rendered per request: SCRAPER_CONTACT_EMAIL is a Worker variable, unknown at build time.
export const dynamic = "force-dynamic";

export const metadata = { title: { absolute: "The Kestrel crawler" }, description: "How Kestrel's crawler identifies itself, follows robots.txt, limits request rates, and how to contact its operators." };

export default route.public(function BotPage() {
  const email = process.env.SCRAPER_CONTACT_EMAIL?.trim();
  return (
    <PageShell width={PAGE_WIDTHS["/bot"]} crumbs="Kestrel / Crawler" title="The Kestrel crawler">
      <div className="ac-page">
        <p className="lede">
          Kestrel tracks state legislatures and Congress. Our crawler reads public legislative records: bills, actions,
          roll calls, hearings, and bill text.
        </p>
        <section className="section">
          <h2>How it behaves</h2>
          <dl className="ac-dl">
            <div>
              <dt>User-Agent</dt>
              <dd>Every request starts with Kestrel/ and links to this page.</dd>
            </div>
            <div>
              <dt>robots.txt</dt>
              <dd>The crawler reads and follows each site&apos;s robots.txt.</dd>
            </div>
            <div>
              <dt>Rate</dt>
              <dd>At most one request per second to any one host.</dd>
            </div>
            <div>
              <dt>Storage</dt>
              <dd>We keep each response we fetch, so a fix on our side never needs a second crawl.</dd>
            </div>
          </dl>
        </section>
        <p className="ac-close">
          {email ? (
            <>
              To report a problem or ask us to slow down, write to <a href={`mailto:${email}`}>{email}</a>.
            </>
          ) : (
            <>To report a problem, use the contact address in the crawler&apos;s User-Agent.</>
          )}
        </p>
      </div>
    </PageShell>
  );
});
