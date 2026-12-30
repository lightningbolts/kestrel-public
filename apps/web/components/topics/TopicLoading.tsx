// What a part of the topic page shows while it is first read (K-951, K-1067): the part's own classes
// with its words swapped for the site's shimmer bars, so nothing moves when it arrives. All are the
// shared in-page skeleton (SkeletonBody), so what replaces them fades in as everywhere else (K-476).
import type { CSSProperties } from "react";
import { SkeletonBody } from "@/components/Reveal";
import { SearchSpinner } from "@/components/Searching";
import { TapWhenDone } from "@/components/Thinking";
import { COPY, fill } from "@/lib/topics/copy";
import { RevealState } from "@/components/topics/RevealState";
import "./topics.css";

const Bar = ({ w }: { w: string }) => <span className="sk sk-text" style={{ "--w": w } as CSSProperties} />;

/** A title still being worked out: its bar, then, in the bar's place, what is being read (K-1130). CSS
 *  alone times it, since a part still streaming runs no scripts. */
const TitleThinking = ({ w, words }: { w: string; words: string }) => (
  <span className="think-title">
    <span className="think-bar"><Bar w={w} /></span>
    <span className="think-words"><SearchSpinner /><span>{words}</span></span>
  </span>
);

/** Rows of a table: a name on the left, a number on the right. */
function Rows({ n }: { n: number }) {
  return (
    <ul className="topic-loading" aria-hidden="true">
      {Array.from({ length: n }, (_, i) => (
        <li key={i}>
          <Bar w={`${9 + ((i * 5) % 7)}em`} />
          <Bar w="3em" />
        </li>
      ))}
    </ul>
  );
}

export function TopicLoading({ panel = false, words, reveal }: {
  panel?: boolean;
  /** What is being read, for a part that can take long. */
  words?: string;
  /** Stands in for the opened legislature's panel, which the page glides to (K-1231). */
  reveal?: string;
}) {
  if (!panel) return <SkeletonBody><Rows n={4} /></SkeletonBody>;
  return (
    <section className={reveal ? "section panel topic-state" : "section panel"} id={reveal ? "state" : undefined} tabIndex={reveal ? -1 : undefined}>
      {reveal ? <RevealState stamp={reveal} /> : null}
      <SkeletonBody say={words}>
        <div className="section-head k-head" aria-hidden="true">
          <h2>{words ? <TitleThinking w="9em" words={words} /> : <Bar w="9em" />}</h2>
        </div>
        <Rows n={4} />
      </SkeletonBody>
    </section>
  );
}

/** The whole answer to a first search: its title, the outcomes, and the map. */
export function TopicResultsLoading({ q }: { q: string }) {
  const words = fill(COPY.thinking_search, { q });
  return (
    <section className="section panel topic-answer">
      <TapWhenDone />
      <SkeletonBody say={`${words}. ${COPY.thinking_later}`}>
        <div className="section-head k-head" aria-hidden="true">
          <h2><TitleThinking w="11em" words={words} /></h2>
          <span className="sk sk-button" style={{ "--w": "168px" } as CSSProperties} />
        </div>
        <span className="sk topic-split" aria-hidden="true" />
        <ul className="topic-outcomes" aria-hidden="true">
          {["5em", "6em", "7em", "9em"].map((w) => (
            <li key={w}>
              <span className="topic-outcome-loading">
                <strong><Bar w="2.5em" /></strong>
                <Bar w={w} />
              </span>
            </li>
          ))}
        </ul>
        <div className="think-map" aria-hidden="true">
          <span className="sk topic-map-loading" />
          <p className="think-later">{COPY.thinking_later}</p>
        </div>
      </SkeletonBody>
    </section>
  );
}

/** The map's as-of line and its sources toggle, in the classes OtherSources draws them with. */
export function SourcesLoading() {
  return (
    <SkeletonBody>
      <p className="source" aria-hidden="true">
        <span className="sk sk-text" />
      </p>
      <div className="source source-list" aria-hidden="true">
        <span className="source-toggle">
          <span className="sk sk-text topic-toggle-bar" />
        </span>
      </div>
    </SkeletonBody>
  );
}
