// Wider topics offered under a topic that matches few bills (K-951). The links render at once and
// their own counts stream in from a separate read; if that read fails or times out, the links stay
// and no count is shown.
import Link from "next/link";
import { Suspense } from "react";
import { formatCount } from "@/lib/format";
import { topicHref, type TopicAddress } from "@/lib/topics/address";
import { COPY, fill } from "@/lib/topics/copy";
import { widerTopics, type Topic, type TopicPart } from "@/lib/topics/interpret";
import { TopicLoading } from "./TopicLoading";
import "./topics.css";

export type PartCount = { key: string; bills: number };

function countText(count: number | null): string | null {
  if (count === null) return null;
  if (count <= 0) return COPY.wider_none;
  return fill(count === 1 ? COPY.wider_count_one : COPY.wider_count_many, {
    count: formatCount(count),
  });
}

function WiderList({
  parts,
  addr,
  counts,
}: {
  parts: readonly TopicPart[];
  addr: TopicAddress;
  counts: readonly PartCount[] | null;
}) {
  const byKey = new Map((counts ?? []).map((c) => [c.key, c.bills] as const));
  return (
    <ul className="topic-wider-list" data-wider-list="">
      {parts.map((part) => {
        const count = counts ? byKey.get(part.key) : undefined;
        const text = countText(count === undefined ? null : count);
        const href = topicHref(addr, { q: part.label, state: null, page: 1 });
        return (
          <li key={part.key}>
            <Link href={href} prefetch={false}>
              {part.label}
            </Link>
            {text ? <span className="note"> {text}</span> : null}
          </li>
        );
      })}
    </ul>
  );
}

async function WiderCounted({
  parts,
  addr,
  counts,
}: {
  parts: readonly TopicPart[];
  addr: TopicAddress;
  counts: Promise<readonly PartCount[] | null>;
}) {
  const resolved = await counts;
  return <WiderList parts={parts} addr={addr} counts={resolved} />;
}

export function WiderTopics({
  topic,
  addr,
  counts,
}: {
  topic: Pick<Topic, "parts">;
  addr: TopicAddress;
  /** Resolves null when the count read failed or timed out. */
  counts: Promise<readonly PartCount[] | null>;
}) {
  const parts = widerTopics(topic.parts);
  if (parts.length === 0) return null;
  return (
    <section className="section panel topic-wider" data-wider-topics="">
      <div className="section-head k-head">
        <h2>{COPY.wider_title}</h2>
      </div>
      <p className="note">{COPY.wider_help}</p>
      <Suspense fallback={<TopicLoading />}>
        <WiderCounted parts={parts} addr={addr} counts={counts} />
      </Suspense>
    </section>
  );
}
