// The bill page's text panels: the versions with their summaries, and the word diff between any two
// versions (spec section 6), drawn by DiffView (K-194, decision 0282). Everything here is
// precomputed by the worker; the page only reads it. Inserted words are underlined, removed words
// struck through and muted (design spec section 8), never colored red or blue (AGENTS.md section 8).
import { VersionLabel } from "@/components/Define";
import { AskAboutButton } from "@/components/assistant/AskAboutButton";
import { type FormAction } from "@/components/ActionForm";
import { MarkReviewedForm } from "@/components/PositionSelect";
import { CompareForm } from "@/components/CompareForm";
import { JumpLink } from "@/components/JumpLink";
import { MenuSelect } from "@/components/MenuSelect";
import { SourceLine } from "@/components/SourceLine";
import { DiffFetch } from "@/components/TextFetch";
import { DiffPlace } from "@/components/DiffPlace";
import { DiffSum, DiffView, NotesElsewhere, type ViewNotes } from "@/components/DiffView";
import { formatDate } from "@/lib/format";
import { billTextAdapter, sourceName } from "@/lib/sources";
import { OutLink } from "@/components/OutLink";
import { Pager } from "@/components/Pager";
import { adjacentSteps, scanStep, withChoice, type Summary, type Version, type VersionDiff as Diff } from "@/lib/data/versions";

function at(loc: [number, number] | null): string {
  return loc ? `Page ${loc[0]}, line ${loc[1]}` : "";
}

/** A version as the From and To menus name it: its label and date, and a scan marked as such. */
export function pickLabel(v: Version): string {
  const dated = v.versionDate ? `${v.label}, ${formatDate(v.versionDate)}` : v.label;
  return v.fromScan ? `${dated} (scanned, cannot compare)` : dated;
}

export function VersionList({
  versions,
  summaries,
}: {
  versions: Version[];
  summaries: Summary[];
}) {
  if (versions.length === 0) return <p className="empty box">No text versions are published yet.</p>;
  const plain = new Map(
    summaries.filter((s) => s.style === "plain").map((s) => [s.versionId, s] as const),
  );
  return (
    <div className="box scroll-x">
      <table className="t stack">
        <thead>
          <tr>
            <th>Version</th>
            <th>Date</th>
            <th className="num">Pages</th>
            <th>Summary</th>
          </tr>
        </thead>
        <tbody>
          {versions.map((v) => {
            const s = plain.get(v.id);
            return (
              <tr key={v.id}>
                <td>
                  <OutLink href={v.url} rel={null} fallback={v.label}>
                    <VersionLabel label={v.label} />
                  </OutLink>
                </td>
                <td className="nowrap" data-label="Date">
                  {v.versionDate ? formatDate(v.versionDate) : ""}
                </td>
                <td className="num" data-label="Pages">
                  {v.pageCount ?? ""}
                </td>
                <td data-label="Summary">
                  {s ? (
                    <>
                      <p className="summary">{s.body}</p>
                      <p className="note">Written by a language model ({s.model}) from this version&apos;s text.</p>
                    </>
                  ) : (
                    <span className="note">{v.hasText ? "No summary yet." : "Text not fetched yet."}</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * A stale position opened for review (K-917, decision 0818): the diff runs from the version the
 * position was set on to the newest, and the banner over it says so and offers Mark position
 * reviewed, a plain form post that works without scripts. The grade stays (decision 0141).
 */
export type ReviewPosition = {
  /** The version label the position was set against, or null when it predates every version. */
  fromVersion: string | null;
  /** Whose position: a client's name, or null for the workspace's own. */
  holder?: string | null;
  /** markReviewedAction bound to the workspace, bill, and client; null for a reader who cannot edit. */
  markReviewed: FormAction | null;
  /** True when an editor has no button because the comparison to review is not shown (K-932). */
  unavailable?: boolean;
  /** The position's stamp as the page read it (K-912), so a changed position is not signed off. */
  expectedUpdatedAt?: string | null;
  /** The newest version compared, so one that arrived unseen is not signed off (K-932). */
  seenVersionId?: string | null;
};

export function ReviewBanner({ review }: { review: ReviewPosition }) {
  return (
    <div className="new-line meta seen-bar review-banner" data-review-position="">
      <span>
        {`Reviewing position set on ${review.fromVersion ?? "no version"}${review.holder ? ` for ${review.holder}` : ""}.`}{" "}
        <span className="note">
          {review.markReviewed
            ? "Marking it reviewed keeps the grade."
            : review.unavailable
              ? "The comparison is not available, so it cannot be marked reviewed here."
              : "A workspace editor can mark it reviewed."}
        </span>
      </span>
      {review.markReviewed ? (
        <MarkReviewedForm
          action={review.markReviewed}
          expectedUpdatedAt={review.expectedUpdatedAt ?? ""}
          seenVersionId={review.seenVersionId ?? null}
        />
      ) : null}
    </div>
  );
}

/**
 * The Ask Kestrel question for a comparison (K-920, decision 0821). It names the bill and both
 * versions by ids that never change, read from the page's own address, because a label such as
 * "Substitute" can be on more than one version. get_bill_text takes the same version_id.
 */
export function changesQuestion(href: string, abbr: string | undefined, from: Version, to: Version): string {
  const path = href.split(/[?#]/)[0]!;
  const open = /^\/bills\/([^/]+)\/([^/]+)\/([^/]+)/.exec(path);
  const own = /^\/w\/[^/]+\/bills\/([^/]+)/.exec(path);
  const state = (open?.[1] ?? abbr)?.toUpperCase();
  const bill = [
    state,
    open ? `session ${open[2]}` : null,
    open ? decodeURIComponent(open[3]!).replace(/-/g, " ").toUpperCase() : null,
    own ? `bill_id ${own[1]}` : null,
  ].filter(Boolean);
  return (
    `What substantive policy changes were made from ${from.label} to ${to.label}? ` +
    "Read both versions, leave out wording and formatting changes, and name the section of each change. " +
    `Bill: ${bill.join(", ")}. From version_id ${from.id} to version_id ${to.id}.`
  );
}

export function VersionDiff({
  href,
  versions,
  pair,
  diff,
  summaries,
  queued = true,
  ask = false,
  keep,
  stored,
  timeZone,
  abbr,
  notes = null,
  reviewPosition = null,
}: {
  /** A stale position under review: the banner and its Mark position reviewed form (K-917). */
  reviewPosition?: ReviewPosition | null;
  /** The legislature's abbreviation: a federal bill's text is cited as Congress's (lib/sources). */
  abbr?: string;
  href: string;
  /** The bill's legislature's zone, for the source line (decision 0114). */
  timeZone?: string;
  versions: Version[];
  pair: [Version, Version] | null;
  diff: Diff | null;
  summaries: Summary[];
  /**
   * Whether a missing diff was sent to the worker. The workspace page queues any pair; the public
   * page reads only what is stored, so it offers the version-to-version steps and no free pair
   * (decision 0056).
   */
  queued?: boolean;
  /**
   * The public page: any pair can be picked, and a pair with no stored diff is asked for from the
   * browser (DiffFetch), which shows it when the worker has stored it (decision 0221).
   */
  ask?: boolean;
  /** Other choices in the address (the public page's `version`), kept when a step is picked. */
  keep?: Record<string, string | null>;
  /**
   * The pairs with a stored diff. When given (the public page), the step links skip a step with
   * none, as the Versions list does, since nothing would queue it. The workspace omits it, because
   * opening a missing step there queues it.
   */
  stored?: { fromId: string; toId: string }[];
  /** The workspace's notes on this bill's text, and its note actions (K-194). Never on a public page. */
  notes?: ViewNotes | null;
}) {
  const withText = versions.filter((v) => v.hasText);
  // Versions not offered in the menus, because their text is not stored yet (K-194).
  const noText = versions.filter((v) => !v.hasText && v.url);
  // Every panel names its source and as-of time, the empty one too (AGENTS.md section 8). With no
  // stored comparison nothing was read, so the line names the source with no read time, as the
  // text box does (decision 0403 section 2, decision 0413).
  const adapter = billTextAdapter(abbr);
  const source = diff?.createdAt ? (
    <SourceLine sources={[{ adapter, asOf: diff.createdAt }]} timeZone={timeZone} />
  ) : (
    <p className="source">From {sourceName(adapter)}.</p>
  );
  const banner = reviewPosition ? <ReviewBanner review={reviewPosition} /> : null;
  if (!pair) {
    return (
      <div>
        {banner}
        <p className="empty box">
          {withText.length === 0
            ? "No version text fetched yet, so there is nothing to compare."
            : "Only one version has text so far, so there is nothing to compare."}
        </p>
        {source}
      </div>
    );
  }
  const [from, to] = pair;
  const steps = adjacentSteps(versions);
  const at_ = steps.findIndex(([a, b]) => a.id === from.id && b.id === to.id);
  const have = stored ? new Set(stored.map((d) => `${d.fromId}:${d.toId}`)) : null;
  const open = (i: number) => !have || have.has(`${steps[i]![0].id}:${steps[i]![1].id}`);
  /** The nearest step from i in direction d that can be opened, or -1. */
  const near = (i: number, d: 1 | -1) => {
    for (let j = i; j >= 0 && j < steps.length; j += d) if (open(j)) return j;
    return -1;
  };
  const prev = at_ > 0 ? near(at_ - 1, -1) : -1;
  const next = at_ >= 0 ? near(at_ + 1, 1) : -1;
  const latest = at_ < 0 ? near(steps.length - 1, -1) : -1;
  const stepHref = (i: number) => {
    const [a, b] = steps[i]!;
    return `${withChoice(href, { from: a.id, to: b.id }, keep)}#diff`;
  };
  const note = summaries.find(
    (s) => s.style === "what_changed" && s.versionId === to.id && s.compareToId === from.id,
  );
  // Which comparison this is, and the steps on either side (K-84). The links replace the history
  // entry, so Back leaves the page instead of walking through each step. When there are changes to
  // read, the pager rides in the comparison's sticky toolbar, so a reader deep in the changes picks
  // the next step where they are (K-719, decision 0698); otherwise it heads the panel. Either way it
  // is marked data-diff-step, so DiffPlace starts the new comparison under the toolbar.
  const inBar = !scanStep(pair) && diff != null && diff.hunks.length > 0;
  const stepNav = (
    <div data-diff-step="">
      <Pager
        className="step-nav"
        label="Steps between versions"
        summary={
          <>
            {inBar ? (
              <>
                <span className="diff-step">
                  {at_ >= 0 ? <>Step {at_ + 1} of {steps.length}<span className="diff-step-names">: {from.label} to {to.label}</span></> : <>{from.label} to {to.label}</>}
                </span>{" "}
                <DiffSum added={diff.wordsAdded} removed={diff.wordsRemoved} places={diff.hunks.length} />
              </>
            ) : (
              <>
                {at_ >= 0 ? `Step ${at_ + 1} of ${steps.length}: ` : ""}
                {from.label} to {to.label}.
              </>
            )}
          </>
        }
        prevHref={at_ >= 0 && steps.length > 1 ? (prev >= 0 ? stepHref(prev) : null) : undefined}
        prevLabel="Previous step"
        nextHref={at_ >= 0 && steps.length > 1 ? (next >= 0 ? stepHref(next) : null) : undefined}
        nextLabel="Next step"
        lastHref={latest >= 0 ? stepHref(latest) : undefined}
        lastLabel="Latest step"
        replace
      />
    </div>
  );
  return (
    <div>
      {banner}
      {inBar ? null : stepNav}
      {(queued || ask) && withText.length > 2 ? (
        // Choosing in either menu compares at once, in place and without a new history entry
        // (CompareForm); with scripts off the browser submits the same GET to #diff (decision 0067).
        <CompareForm action={href}>
          {/* A GET form drops the page's query, so the version the page shows rides along. */}
          {Object.entries(keep ?? {}).map(([k, v]) =>
            v != null && k !== "from" && k !== "to" ? <input key={k} type="hidden" name={k} value={v} /> : null,
          )}
          <span className="label-inline">From</span>
          <MenuSelect
            name="from"
            label="Compare from"
            defaultValue={from.id}
            options={withText.map((v) => ({ value: v.id, label: pickLabel(v) }))}
            submitOnChange
          />
          <span className="label-inline">To</span>
          <MenuSelect
            name="to"
            label="Compare to"
            defaultValue={to.id}
            options={withText.map((v) => ({ value: v.id, label: pickLabel(v) }))}
            submitOnChange
          />
          <noscript>
            <button className="btn" type="submit">
              Compare
            </button>
          </noscript>
        </CompareForm>
      ) : null}
      {noText.length > 0 ? (
        <p className="note mt-2">
          Text not fetched yet; read the official text for{" "}
          {noText.map((v, i) => (
            <span key={v.id}>
              {i > 0 ? ", " : ""}
              <OutLink href={v.url} rel={null} fallback={v.label}>
                {v.label}
              </OutLink>
            </span>
          ))}
          .
        </p>
      ) : null}
      {note ? (
        <div className="mt-4">
          <p className="summary">{note.body}</p>
          <p className="note">Written by a language model ({note.model}) from the changes below.</p>
        </div>
      ) : null}
      {inBar ? (
        <p className="mt-3">
          <AskAboutButton small label="Ask about policy changes" question={changesQuestion(href, abbr, from, to)} />
        </p>
      ) : null}
      {scanStep(pair) ? (
        <p className="empty box mt-3">
          {`No word-by-word comparison or summary is available between ${from.label} and ${to.label} because ${
            to.fromScan ? to.label : from.label
          } was read from a scan by OCR. Misread characters would appear as changes, so compare the official texts directly.`}
        </p>
      ) : !diff && ask ? (
        <div className="mt-3">
          <DiffFetch key={`${from.id}:${to.id}`} from={from} to={to} />
        </div>
      ) : !diff ? (
        <p className="empty box mt-3">
          {queued
            ? `Comparing ${from.label} to ${to.label}. Reload in a minute to see the changes.`
            : `No comparison of ${from.label} to ${to.label} is available yet.`}
        </p>
      ) : diff.hunks.length === 0 ? (
        <>
          <p className="empty box mt-3">
            {to.label} has the same text as {from.label}.
          </p>
          {notes ? <NotesElsewhere notes={notes} list={notes.list} from={from} to={to} /> : null}
        </>
      ) : (
        <>
          {diff.hunks.length > 1 ? (
            <nav className="places mt-3" aria-label="Changes">
              <span className="label-inline">Go to change</span>
              {diff.hunks.map((h, i) => (
                <JumpLink key={i} to={`change-${i + 1}`} label={`Change ${i + 1}${h.new_at ? `, ${at(h.new_at).toLowerCase()}` : ""}`}>
                  {i + 1}
                </JumpLink>
              ))}
            </nav>
          ) : null}
          {/* Keyed by the pair, so an open note form never carries over to another comparison. */}
          <DiffView
            key={`${from.id}:${to.id}`}
            from={{ id: from.id, label: from.label }}
            to={{ id: to.id, label: to.label }}
            hunks={diff.hunks}
            wordsAdded={diff.wordsAdded}
            wordsRemoved={diff.wordsRemoved}
            notes={notes}
            steps={stepNav}
          />
        </>
      )}
      {source}
      <DiffPlace key={`${from.id}:${to.id}`} />
    </div>
  );
}
