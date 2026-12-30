import type { StageChange } from "@/lib/data/bills";
import { Define } from "@/components/Define";
import { formatDate } from "@/lib/format";
import { isFinal, pipsFilled, stageLabel, stagesFor, type Stage } from "@/lib/stages";

/**
 * What a stage means, in one plain sentence for a reader new to a legislature (K-919). It keeps the
 * label's own exceptions: Congress's President and D.C.'s Mayor, a one-chamber legislature (`sole`),
 * and a simple resolution, which its own chamber's adoption finishes.
 */
export function stageMeaning(stage: Stage, abbr?: string, sole?: string | null, simpleResolution = false): string {
  const executive = abbr === "us" ? "President" : abbr === "dc" ? "Mayor" : "governor";
  switch (stage) {
    case "introduced":
      return simpleResolution ? "Filed, and waiting for its chamber to act." : "Filed and given a number. No committee has acted on it yet.";
    case "in_committee":
      return "A committee is reviewing it and may hold a hearing, change it, or leave it there.";
    case "passed_committee":
      return "A committee approved it. A vote of the full chamber comes next.";
    case "passed_origin":
      return simpleResolution
        ? "Its chamber adopted it. A resolution of one chamber goes no further."
        : "The chamber where it started passed it. The other chamber takes it up next.";
    case "in_second_chamber":
      return "The other chamber is reviewing it, with its own committees and vote.";
    case "passed_both":
      return sole
        ? `The ${sole}, the only chamber, passed it. It goes to the ${executive} next.`
        : `Both chambers passed it. It goes to the ${executive} once they agree on the same text.`;
    case "to_executive":
      return `The ${executive} can sign it, veto it, or in some cases let it become law without a signature.`;
    case "enacted":
      return "It became law.";
    case "vetoed":
      return `The ${executive} rejected it. It is not law unless the legislature overrides the veto.`;
    case "dead":
      return "It can no longer move forward this session.";
  }
}

export function StageBar({
  stage,
  lastLive,
  abbr,
  simpleResolution = false,
}: {
  stage: Stage;
  lastLive?: Stage | null;
  abbr?: string;
  /** A one-chamber resolution has two steps, Introduced and Adopted (K-603). */
  simpleResolution?: boolean;
}) {
  const filled = pipsFilled(stage, lastLive, simpleResolution);
  const label = stageLabel(stage, abbr, null, simpleResolution);
  const steps = stagesFor(null, simpleResolution);
  return (
    <span className="stage" aria-label={`Stage: ${label}`}>
      <span className="pips" aria-hidden="true">
        {steps.map((s, i) => (
          <span key={s} className={i < filled ? "pip on" : "pip"} />
        ))}
      </span>
      <Define title={stageMeaning(stage, abbr, null, simpleResolution)}>{label}</Define>
    </span>
  );
}

/**
 * The bill page's track (K-379, decision 0450): the stage bar drawn large under the title, one step
 * per stage with its name and the day the bill reached it. The steps, their names, and the filled
 * count are the stage bar's; the days come from the stage changes the bill page already reads.
 * The first step not yet reached says "Not yet" while the bill can still move.
 */
export function StageTrack({
  stage,
  lastLive,
  abbr,
  sole,
  introducedOn,
  changes,
  simpleResolution = false,
}: {
  stage: Stage;
  lastLive?: Stage | null;
  abbr?: string;
  /** The one chamber's name in a one-chamber legislature, which has no second-chamber steps. */
  sole?: string | null;
  introducedOn?: string | null;
  /** Stage changes, oldest first. */
  changes: StageChange[];
  /** A one-chamber resolution has two steps, Introduced and Adopted (K-603). */
  simpleResolution?: boolean;
}) {
  const filled = pipsFilled(stage, lastLive, simpleResolution);
  const steps = stagesFor(sole, simpleResolution);
  const reached = (s: Stage) => steps.indexOf(s) < filled;
  const done = steps.filter(reached).length;
  // The newest day each stage was reached; a bill that went back and forth keeps its latest.
  const day = new Map<string, string>();
  for (const c of changes) if (c.occurredOn) day.set(c.to, c.occurredOn);
  if (introducedOn) day.set("introduced", introducedOn);
  const current = isFinal(stage) && stage !== "enacted" ? null : steps.filter(reached).at(-1);
  const next = isFinal(stage) ? null : steps.find((s) => !reached(s));
  const label = stageLabel(stage, abbr, sole, simpleResolution);
  return (
    <ol
      className="stage-track"
      aria-label={`Stage: ${label}, ${done} of ${steps.length} steps`}
    >
      {steps.map((s) => {
        const on = reached(s);
        const when = on ? day.get(s) : null;
        return (
          <li key={s} className={on ? (s === current ? "on now" : "on") : undefined} aria-current={s === current ? "step" : undefined}>
            <span className="st-bar" aria-hidden="true" />
            <span className="st-name">
              <Define title={stageMeaning(s, abbr, sole, simpleResolution)}>{stageLabel(s, abbr, sole, simpleResolution)}</Define>
            </span>
            {when ? <span className="st-when">{formatDate(when)}</span> : s === next ? <span className="st-when">Not yet</span> : null}
          </li>
        );
      })}
    </ol>
  );
}
