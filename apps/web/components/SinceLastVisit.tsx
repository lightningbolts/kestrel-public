// "Changed since your last visit" on a workspace bill page: the exact events Kestrel detected after
// the reader's last look, with the time of each in the reader's own zone. The yellow bill number
// says something is new; this says what (owner, 2026-12-08). It reads the same floor as the mark.
// K-997: an untracked bill opened from an alert shows the event the alert named in the same row
// markup, and either box carries at most one next step that links an existing section on the page.
import type { BillChange } from "@/lib/data/seen";
import { formatDate, plural } from "@/lib/format";
import { COPY } from "@/lib/alertEventCopy";
import { SponsorNames } from "@/components/SponsorNames";
import { sponsorsLine } from "@/lib/eventText";
import { LocalTime } from "./LocalTime";

export type EventNextStep = { href: "#positions" | "#hearings"; label: string };

/** Rows shown before the rest fold, so a busy bill's own page still starts near the top (K-1063). */
const SHOWN = 5;

/** One row for a run of sponsors added (or removed) together, naming them all (K-1063). */
export function groupChanges(changes: readonly BillChange[]): BillChange[] {
  const out: BillChange[] = [];
  const at = new Map<string, { i: number; names: string[] }>();
  for (const c of changes) {
    if (!c.sponsor) {
      out.push(c);
      continue;
    }
    const key = `${c.sponsor.change}|${c.detectedAt.slice(0, 10)}`;
    const found = at.get(key);
    if (!found) {
      at.set(key, { i: out.length, names: [c.sponsor.name] });
      out.push(c);
      continue;
    }
    if (!found.names.includes(c.sponsor.name)) found.names.push(c.sponsor.name);
    // One day's line stands for several days in the record, so it names no single action day.
    out[found.i] = { ...out[found.i]!, text: sponsorsLine(c.sponsor.change, found.names), names: found.names, occurredOn: null };
  }
  return out;
}

function ChangeRow({ change, timeZone }: { change: BillChange; timeZone: string }) {
  // A hearing's own date is in its text; "Action" would call the hearing day an action (K-757).
  const acted = change.occurredOn && !change.type?.startsWith("hearing.") ? `Action ${formatDate(change.occurredOn)} · ` : "";
  return (
    <li>
      <span className="since-text">{change.text}</span>
      <SponsorNames names={change.names} />
      {change.source ? <span className="note">{change.source}</span> : null}
      <span className="note">
        {acted}Detected <LocalTime at={change.detectedAt} fallbackZone={timeZone} />
      </span>
    </li>
  );
}

function EventRows({ changes, timeZone }: { changes: BillChange[]; timeZone: string }) {
  return (
    <ul className="since-list plain-list">
      {changes.map((c) => (
        <ChangeRow key={c.id} change={c} timeZone={timeZone} />
      ))}
    </ul>
  );
}

function NextStepLink({ nextStep }: { nextStep?: EventNextStep | null }) {
  if (!nextStep) return null;
  return (
    <p className="since-next">
      <a href={nextStep.href}>{nextStep.label}</a>
    </p>
  );
}

export function SinceLastVisit({
  changes,
  since,
  timeZone,
  nextStep = null,
}: {
  changes: BillChange[];
  since: string;
  timeZone: string;
  nextStep?: EventNextStep | null;
}) {
  if (changes.length === 0) return null;
  const rows = groupChanges(changes);
  return (
    <section className="section since-visit box pad" id="since-last-visit" aria-labelledby="since-visit-h">
      <div className="section-head k-head">
        <h2 id="since-visit-h">Changed since your last visit</h2>
        <span className="note">
          {plural(changes.length, "change")} since <LocalTime at={since} fallbackZone={timeZone} />
        </span>
      </div>
      <EventRows changes={rows.slice(0, SHOWN)} timeZone={timeZone} />
      {rows.length > SHOWN ? (
        <details className="more since-more">
          <summary>{`Show ${rows.length - SHOWN} more`}</summary>
          <EventRows changes={rows.slice(SHOWN)} timeZone={timeZone} />
        </details>
      ) : null}
      <NextStepLink nextStep={nextStep} />
    </section>
  );
}

export function AlertEvent({
  event,
  timeZone,
  nextStep = null,
}: {
  event: BillChange;
  timeZone: string;
  nextStep?: EventNextStep | null;
}) {
  return (
    <section className="section since-visit box pad" id="from-alert" aria-labelledby="from-alert-h">
      <div className="section-head k-head">
        <h2 id="from-alert-h">{COPY.alertHeading}</h2>
      </div>
      <EventRows changes={[event]} timeZone={timeZone} />
      <p className="note since-alert-note">{COPY.alertNote}</p>
      <NextStepLink nextStep={nextStep} />
    </section>
  );
}
