// The public topic comparison page (K-951): compare bill counts, outcomes, and code section headings
// across Congress and every state. The head, form, and searched terms render at once; the cube and
// code-heading reads start together and stream into their panels, with a fixed-height loading block
// and a timeout shown in place of a panel. All reads live in lib/topics/reads.ts; the body is shared
// with the workspace page.
import type { Metadata } from "next";
import Link from "next/link";
import * as route from "@/lib/route";
import { PageShell } from "@/components/PageShell";
import { ShareButton } from "@/lib/workspace-slots/client";
import { TopicPageView } from "@/components/topics/TopicPageView";
import { COPY } from "@/lib/topics/copy";
import { parseTopicAddress } from "@/lib/topics/address";
import { readTopicLaw } from "@/lib/topics/law/read";

export const dynamic = "force-dynamic";

type SP = Record<string, string | string[] | undefined>;

export async function generateMetadata({
  searchParams,
}: {
  searchParams?: Promise<SP>;
}): Promise<Metadata> {
  const addr = parseTopicAddress((await searchParams) ?? {});
  if (!addr.q) return { title: COPY.page_title };
  const lower = COPY.page_title.charAt(0).toLowerCase() + COPY.page_title.slice(1);
  return { title: `${addr.q}: ${lower}`, robots: { index: false } };
}

export default route.public(async function TopicsPage({
  searchParams,
}: {
  searchParams?: Promise<SP>;
} = {}) {
  const addr = parseTopicAddress((await searchParams) ?? {});
  const lawRead = await readTopicLaw(addr);
  const crumbs = (
    <>
      <Link href="/">Kestrel</Link> / <Link href="/dashboards">Dashboards</Link> / Topics
    </>
  );
  return (
    <PageShell
      crumbs={crumbs}
      title={COPY.page_title}
      below={addr.q ? undefined : <p className="k-lede">{COPY.page_lede}</p>}
      actions={
        <ShareButton
          target={{
            type: "topics",
            id: addr.q ? `topic:${addr.q.toLowerCase()}` : "topics",
            url: addr.q ? `/dashboards/topics?q=${encodeURIComponent(addr.q)}` : "/dashboards/topics",
            title: addr.q ? `${addr.q} — ${COPY.page_title}` : COPY.page_title,
          }}
        />
      }
    >
      <TopicPageView addr={addr} lawRead={lawRead} />
    </PageShell>
  );
});
