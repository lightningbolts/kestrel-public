"use client";
// "Compare the law" on any topic (K-1082, decision 0940), on the public page and in a workspace. It
// says what will happen and what it costs before it starts, shows how far it is, and can be stopped;
// what was read stays. The button and the line under it keep their places throughout. While it runs it
// says which states are being read and marks each one off (K-1130, decision 0950).
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { getKey } from "@/lib/workspace-slots/client";
import { plural } from "@/lib/format";
import { askFewer, cameFrom, IDLE, lawPhase, leaveAt, startLaw, stopLaw, wantsFewer, watchLaw, type LawPhase } from "@/lib/topics/law/live";
import { SegThumb } from "@/components/SegThumb";
import { TOGETHER, requests, type LawAllowance } from "@/lib/topics/law/cost";
import type { LawStop } from "@/lib/topics/law/run";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { joinNames } from "@/lib/topics/names";

const ENDED: Record<LawStop, string> = {
  key_rejected: "Your AI provider did not accept the key. Check it on the AI models page.",
  provider_limited: "Your AI provider is limiting requests. Wait a few minutes, then continue.",
  limit_reached: "You have started every comparison your plan includes in 7 days. Ones you already started can still be finished.",
  refused: "Your model did not plan a comparison for this topic. Try again, name the part you mean, such as “AI in hiring”, or choose a larger model on the AI models page.",
  unreadable: "The model's plan could not be used. Try again, or choose a larger model on the AI models page.",
  too_few: "Too few states have law on the same questions about this topic, so no comparison was made. Try a wider topic, or try again for other questions.",
  no_law: "No law on this topic was found in the codes Kestrel holds. Try other words for it, such as the name a statute would use.",
  unauthorized: "Sign in to compare the law with your own AI model.",
  failed: "The comparison could not start. Try again.",
  stopped: "Stopped. What was read is kept.",
};

const nameOf = (abbr: string) => TOPIC_PLACES[abbr] ?? abbr.toUpperCase();

/** What the plan leaves, last heard for each topic, so controls drawn anew say it at once. */
const heard = new Map<string, LawAllowance>();

/** The comparisons a reader with a saved key has left (K-1193), asked for again as a run starts and ends. */
function useAllowance(q: string, phase: LawPhase["kind"]): LawAllowance | null {
  const [allowance, setAllowance] = useState<LawAllowance | null>(() => heard.get(q) ?? null);
  useEffect(() => {
    if (!getKey()) return;
    const own = new AbortController();
    void fetch(`/api/topics/law?q=${encodeURIComponent(q)}`, { signal: own.signal })
      .then((res) => (res.ok ? (res.json() as Promise<LawAllowance>) : null))
      .then((got) => { if (got) { heard.set(q, got); setAllowance(got); } })
      .catch(() => undefined);
    return () => own.abort();
  }, [q, phase]);
  return allowance;
}

const opens = (at: string) => new Date(at).toLocaleString("en-US", { weekday: "long", month: "long", day: "numeric", hour: "numeric", minute: "2-digit" });

/** The limit in whole comparisons, never in requests: those are between the reader and their provider. */
export function allowanceLine(a: LawAllowance | null): string {
  if (!a) return "The limit counts whole comparisons over 7 days. Finishing one you started is not counted again.";
  if (a.begun) return "You already started this comparison, so finishing it is not counted again.";
  const left = Math.max(0, a.limit - a.used);
  if (left > 0) return `This uses 1 of the ${plural(left, "comparison")} you have left. Your plan includes ${a.limit} in any 7 days.`;
  return `You have used the ${a.limit} comparisons your plan includes in 7 days.${a.next ? ` The next one opens ${opens(a.next)}.` : ""} Ones you already started can still be finished.`;
}

/** What is left at the pace so far, in words. */
function timeLeft(ms: number): string {
  const minutes = Math.ceil(ms / 60_000);
  return minutes <= 1 ? " Less than a minute left." : ` About ${minutes} minutes left.`;
}

/** The states as one bar, a cell each: waiting, being read, read, or not readable. */
function StatesBar({ phase }: { phase: LawPhase }) {
  const busy = phase.kind === "planning" || phase.kind === "reading";
  const states = busy ? phase.states : [];
  const cell = (abbr: string) =>
    phase.kind !== "reading" ? "plan" : phase.read.includes(abbr) ? "read" : phase.failed.includes(abbr) ? "failed" : phase.reading.includes(abbr) ? "reading" : "left";
  const done = phase.kind === "reading" ? phase.read.length + phase.failed.length : undefined;
  return (
    <div className="topic-compare-bar" role="progressbar" aria-label="States read" aria-valuemin={0} aria-valuemax={states.length || 1} aria-valuenow={done} data-on={busy ? "" : undefined}>
      {states.map((abbr, i) => <i key={abbr} data-state={cell(abbr)} title={nameOf(abbr)} style={{ "--i": i } as CSSProperties} />)}
    </div>
  );
}

export function CompareLaw({ q, name, read, held, bare, again = false }: { q: string; name: string; read: string[]; held: string[]; /** Shown under a comparison already on the page. */ bare: boolean; /** That comparison is in the older format; `read` is what a new one has read (K-1184). */ again?: boolean }) {
  const router = useRouter();
  const left = held.filter((abbr) => !read.includes(abbr));
  const watch = useCallback((changed: () => void) => watchLaw(q, changed, () => router.refresh()), [q, router]);
  const phase = useSyncExternalStore(watch, () => lawPhase(q), () => IDLE);
  const fewer = useSyncExternalStore(watch, () => wantsFewer(q), () => false);
  const allowance = useAllowance(q, phase.kind);
  const [need, setNeed] = useState<"key" | null>(null);
  const controlsRef = useRef<HTMLDivElement>(null);
  // The first states turn this section into the map while the run goes on. The controls are drawn
  // anew there, so the page moves by as much as they did and they stay under the reader's eye.
  useLayoutEffect(() => {
    const el = controlsRef.current;
    if (!el) return;
    const from = cameFrom(q);
    if (from !== null && from > 0 && from < window.innerHeight) window.scrollBy({ top: el.getBoundingClientRect().top - from, behavior: "instant" });
    return () => { if (el.isConnected) leaveAt(q, el.getBoundingClientRect().top); };
  }, [q]);
  if (left.length === 0 && phase.kind === "idle") return null;
  const busy = phase.kind === "planning" || phase.kind === "reading";

  const start = () => {
    const key = getKey();
    if (!key) return setNeed("key");
    setNeed(null);
    void startLaw(q, left, key);
  };

  const { usual, most } = requests(left.length, read.length === 0, fewer);
  const cost = (more: boolean) => `about ${usual} to ${plural(most, more ? "more request" : "request")} to your own AI model, on your key, and a few more if a state has to be tried again`;
  const line = (() => {
    if (need === "key") return <>This uses your own AI model. <Link href="/account/ai" prefetch={false}>Add a key on the AI models page</Link>, then come back.</>;
    if (phase.kind === "planning") return <><strong>Choosing the questions that tell states apart</strong><span className="think-later">Next it reads {plural(phase.states.length, "state")}, a few at a time. You can keep reading this page.</span></>;
    if (phase.kind === "reading") {
      const { reading, read: done, failed, states, pace, waiting } = phase;
      const n = done.length + failed.length;
      return (
        <>
          <strong>{waiting ? "Your AI provider asked for a pause. This goes on by itself" : reading.length ? `Reading ${joinNames(reading.map(nameOf))}` : "Putting the answers together"}</strong>
          <span>{`${n} of ${plural(states.length, "state")} read${failed.length ? `, ${failed.length} could not be` : ""}.`}{pace !== null && !waiting && n < states.length ? timeLeft(pace * (states.length - n)) : null}</span>
        </>
      );
    }
    if (phase.kind === "ended") {
      const { ended, failed } = phase.run;
      if (ended !== "done") return <>{ENDED[ended]}{ended === "unauthorized" ? <> <Link href={`/sign-in?next=${encodeURIComponent(`${location.pathname}${location.search}`)}`} prefetch={false}>Sign in</Link></> : null}</>;
      return failed.length > 0 ? `${plural(failed.length, "state")} could not be read. Try them again.${again ? " The older comparison stays until then." : ""}` : "Every state Kestrel holds has been read.";
    }
    if (again) {
      return read.length > 0
        ? `A new comparison has read ${read.length} of ${plural(held.length, "state")}. Finishing it takes ${cost(true)}. This one stays until then.`
        : `A new comparison searches the text of the law for each question and checks every answer once or twice. It takes ${cost(false)}. This one stays until it is ready.`;
    }
    return `This takes ${cost(false)}. Every answer is checked once or twice. The result is kept for every reader, so nobody pays for it twice.`;
  })();
  // The run just ended with every state read: the line says so, and there is nothing left to start.
  const over = !busy && left.length === 0;
  const button = busy ? "Stop" : over ? "All states read" : again ? (read.length > 0 ? "Finish comparing" : "Compare again") : read.length > 0 ? `Read the other ${plural(left.length, "state")}` : "Compare the law";
  // One state left has no other to share a request with; the choice stays in its place, so the button does too.
  const alone = left.length < 2;
  const how = (
    <div className="topic-compare-how">
      <div className="seg" role="group" aria-label="How to read the states">
        <SegThumb />
        <button type="button" aria-pressed={!fewer} disabled={busy || alone} onClick={() => askFewer(q, false)}>One state at a time</button>
        <button type="button" aria-pressed={fewer} disabled={busy || alone} onClick={() => askFewer(q, true)}>Use less AI quota</button>
      </div>
      <p className="note">{over ? "No state is left to read." : alone && !busy ? "One state is left, with no other to share a request." : fewer ? `Reads each state alone, then checks ${TOGETHER} states' answers in one request.` : "Reads and checks each state in requests of its own."}</p>
    </div>
  );
  const controls = (
    <>
    {how}
    <div ref={controlsRef} className="topic-compare" data-in-place="" data-busy={busy ? "" : undefined}>
      <button type="button" disabled={over} className={busy || bare ? "btn" : "btn primary"} onClick={busy ? () => stopLaw(q) : start}>{button}</button>
      <div className="topic-compare-line">
        {/* Said aloud once a step, not once a state: the bar carries the count. */}
        <p className="sr-only" role="status">{phase.kind === "planning" ? "Choosing the questions that tell states apart." : phase.kind === "reading" ? `Reading ${plural(phase.states.length, "state")}.` : null}</p>
        <p className="note" role={busy ? undefined : "status"}>{line}</p>
        <StatesBar phase={phase} />
      </div>
    </div>
    <p className="note topic-compare-left">{allowanceLine(allowance)}</p>
    </>
  );
  if (bare) return controls;
  return (
    <section className="section panel topic-policies" aria-labelledby="topic-compare-title">
      <div className="section-head k-head"><h2 id="topic-compare-title">{`How does state law on ${name} compare?`}</h2></div>
      <p className="note">
        {`Nobody has compared the law on this topic yet. Your AI model can read the sections of ${plural(held.length, "state code")} that Kestrel holds, find the questions on which states differ, sort the states by their answers, and quote the words each answer rests on. An AI model can be wrong, so treat the result as a place to start, not as legal advice.`}
      </p>
      {controls}
    </section>
  );
}
