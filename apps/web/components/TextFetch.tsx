"use client";
// The wait for a version's text or a comparison (decision 0221). The bill text page draws TextFetch
// when the version it would show has no text yet, and DiffFetch when the pair the reader picked
// with "Compare with" has no stored diff. On mount it asks /api/text-request to fetch the text, which puts the
// version ahead of the backlog, then asks again every FAST_POLL_MS for the first minute and every POLL_MS after. When the text is stored it reloads
// the page's data (router.refresh), so the text appears in place. After WAIT_MS it stops asking and
// says so; Reload asks again. When the official site did not answer the last fetch (decision 0293)
// it stops asking at once and says the site is not answering. The ask runs in the browser, not in the page render, so a link
// prefetch or a crawler without JavaScript queues nothing. Without JavaScript the box keeps its
// link to the official text.
//
// K-319 (decision 0392): the first render only says Kestrel is checking, and the fetching line
// shows after the route says a fetch is queued or running, so a page without JavaScript never
// promises one. A version on a site Kestrel does not fetch, or one whose fetch failed for good,
// gets its final line from the server (`final`), and the box asks for nothing.
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { TextFinal, TextState } from "@/lib/data/textRequests";
import { safeExternalUrl } from "@/lib/url";

// The worker answers a comparison in a few seconds (K-207), so the first minute asks every 2
// seconds, and after that every 20.
const FAST_POLL_MS = 2_000;
const FAST_FOR_MS = 60_000;
const POLL_MS = 20_000;
const WAIT_MS = 10 * 60_000;

type Phase = "asking" | TextState | "slow";

/** What the page waits for: one version's text, or the comparison of two versions. */
export type WaitFor = { versionId: string } | { fromId: string; toId: string };

export function TextFetch({
  versionId,
  label,
  url,
  bill,
  state,
  final = null,
}: {
  versionId: string;
  label: string;
  /** The official text's address as stored; the link is left out unless it is http or https. */
  url: string | null;
  /** The bill's number ("HB 1772"), which the checking and final lines name; else the label. */
  bill?: string;
  /** The legislature's name ("Oklahoma"), which the blocked line names; without it, the unavailable line. */
  state?: string;
  /**
   * The page's own answer, read on the server (decision 0392): a site Kestrel does not fetch, or a
   * fetch that failed for good. The box says it at once and asks the worker for nothing.
   */
  final?: TextFinal | null;
}) {
  const href = safeExternalUrl(url);
  const name = bill ?? label;
  const read = href ? (
    <>
      {" "}
      <a href={href}>Read {label} in the official text</a>.
    </>
  ) : null;
  const copy: Copy = {
    asking: <>Checking for the text of {name}.{read}</>,
    waiting: (
      <>
        Kestrel is fetching the text of {label} from the official site. It usually takes a minute or two, and the text
        appears here when it arrives.{read}
      </>
    ),
    slow: (
      <>
        The text of {label} is taking longer than usual to fetch from the official site.
        {href ? (
          <>
            {" "}
            <a href={href}>Read {label} in the official text</a>, or
          </>
        ) : (
          " Try again later, or"
        )}
      </>
    ),
    ready: <>The text of {label} is ready. Loading it now.</>,
    blocked: state ? (
      <>
        {state}&apos;s legislative website restricts automated access, so Kestrel cannot load the text of {name}.{read}
      </>
    ) : undefined,
    unavailable: <>Kestrel could not load the text of {name} from the official site.{read}</>,
    not_answering: (
      <>
        The official site is not answering, so Kestrel cannot load the text of {label} now.
        {href ? (
          <>
            {" "}
            <a href={href}>Open {label} on the official site</a>.
          </>
        ) : null}
      </>
    ),
  };
  if (final) return <FinalLine copy={copy} phase={final} />;
  return <WorkerWait ask={{ versionId }} copy={copy} />;
}

/** The comparison of two versions with text that has no stored diff yet (decision 0221). */
export function DiffFetch({
  from,
  to,
}: {
  from: { id: string; label: string; url?: string };
  to: { id: string; label: string; url?: string };
}) {
  const pair = `${from.label} to ${to.label}`;
  const fromHref = safeExternalUrl(from.url);
  const toHref = safeExternalUrl(to.url);
  // While the worker compares, both official texts are a click away (K-194).
  const official =
    fromHref && toHref ? (
      <>
        {" "}
        Until then, read the official texts: <a href={fromHref}>{from.label}</a> and <a href={toHref}>{to.label}</a>.
      </>
    ) : null;
  return (
    <WorkerWait
      ask={{ fromId: from.id, toId: to.id }}
      copy={{
        asking: (
          <>
            Checking for a comparison of {pair}.{official}
          </>
        ),
        waiting: (
          <>
            Comparing {pair}. It usually takes under a minute, and the changes appear here when they are ready.
            {official}
          </>
        ),
        slow: <>Comparing {pair} is taking longer than usual. Try again later, or</>,
        ready: <>The comparison of {pair} is ready. Loading it now.</>,
        unavailable: <>No comparison of {pair} is available.</>,
      }}
    />
  );
}

type Copy = Record<"waiting" | "slow" | "ready" | "unavailable", ReactNode> & {
  /** The first line, before /api/text-request answers; the waiting line when not given. */
  asking?: ReactNode;
  not_answering?: ReactNode;
  blocked?: ReactNode;
};

/** A final answer: no request, no live region, the official link when there is one. */
function FinalLine({ copy, phase }: { copy: Copy; phase: TextFinal }) {
  const line = phase === "blocked" ? copy.blocked : phase === "not_answering" ? copy.not_answering : null;
  return <p className="empty box">{line ?? copy.unavailable}</p>;
}

function WorkerWait({ ask: what, copy }: { ask: WaitFor; copy: Copy }) {
  const body = JSON.stringify(what);
  const router = useRouter();
  const [phase, setPhase] = useState<Phase>("asking");
  const started = useRef(Date.now());
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const ask = useCallback(async () => {
    let state: TextState = "unavailable";
    try {
      const res = await fetch("/api/text-request", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body,
      });
      if (res.ok) state = ((await res.json()) as { state: TextState }).state;
      else if (res.status === 429) state = "waiting";
    } catch {
      state = "waiting";
    }
    if (state === "ready") {
      setPhase("ready");
      router.refresh();
      return;
    }
    if (state === "unavailable" || state === "not_answering" || state === "blocked") {
      setPhase(state);
      return;
    }
    if (Date.now() - started.current >= WAIT_MS) {
      setPhase("slow");
      return;
    }
    setPhase("waiting");
    const fast = Date.now() - started.current < FAST_FOR_MS;
    timer.current = setTimeout(() => void ask(), fast ? FAST_POLL_MS : POLL_MS);
  }, [router, body]);

  useEffect(() => {
    started.current = Date.now();
    void ask();
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [ask]);

  if (phase === "unavailable" || phase === "not_answering" || phase === "blocked") {
    return <FinalLine copy={copy} phase={phase} />;
  }
  if (phase === "ready") {
    return (
      <p className="empty box" role="status">
        {copy.ready}
      </p>
    );
  }
  if (phase === "slow") {
    return (
      <p className="empty box" role="status">
        {copy.slow}{" "}
        <button
          type="button"
          className="btn link"
          onClick={() => {
            started.current = Date.now();
            setPhase("asking");
            void ask();
          }}
        >
          check again
        </button>
        .
      </p>
    );
  }
  // Until the route answers, the box only says Kestrel is checking: a version on a site that
  // forbids us, or one whose fetch died, must never promise a fetch (decision 0392).
  return (
    <p className="empty box" role="status" aria-live="polite">
      {phase === "asking" ? copy.asking ?? copy.waiting : copy.waiting}
    </p>
  );
}
