// How to weigh in (spec section 18, B8; design spec section 11; decision 0249): the next public
// hearing on a bill, when testimony sign-in closes, which of the reader's legislators sit on that
// committee, and the official sign-up and comment links. The bill page shows it in its aside, and
// /embed/bills/... shows the same box as a link card a group can put on its own site. It is a server
// component with no client script, so it reads the same with scripts off.
import Link from "next/link";
import { PersonName } from "@/components/PersonName";
import { SourceLine } from "@/components/SourceLine";
import { roleWord } from "@/components/MemberCard";
import type { HearingRow } from "@/lib/data/public";
import type { CommitteeSeat, SignInClose } from "@/lib/weighIn";
import { formatDate } from "@/lib/format";
import { siteUrl } from "@/lib/site";

export type WeighInHearing = Pick<
  HearingRow,
  "day" | "time" | "committeeName" | "location" | "status" | "adapter" | "asOf"
>;


/**
 * The reader's legislators on the hearing's committee: "unknown" with no saved address, else the
 * ones who sit on it (possibly none). Null when the hearing names no committee, or on the link
 * card, which cannot read the reader's cookie on another site.
 */
export type ReaderSeats = { kind: "unknown" } | { kind: "known"; seats: CommitteeSeat[] } | null;

export function WeighIn({
  billIdentifier,
  stateName,
  hearing,
  close,
  signupUrl,
  hasSignupLink,
  commentUrl,
  seats,
  timeZone,
  card = false,
  billUrl,
  embedSnippet,
  fallback = null,
  closedNotice = null,
}: {
  billIdentifier: string;
  /** The legislature's name, so a card on another site says "Washington HB 2114" (K-603). */
  stateName?: string;
  hearing: WeighInHearing | null;
  close: SignInClose | null;
  /** A final bill's or adopted resolution's one-line closure, which replaces the actions. */
  closedNotice?: string | null;
  /** The filled-in testimony sign-up link for this hearing, or null. */
  signupUrl: string | null;
  /** Whether the legislature has a testimony sign-up link on file at all. */
  hasSignupLink: boolean;
  /** The official comment form, or null when there is none or the bill takes no comments. */
  commentUrl: string | null;
  seats: ReaderSeats;
  timeZone: string;
  /** The embeddable link card: links leave the frame, and the box links back to the bill. */
  card?: boolean;
  /** The bill page's full address, for the link card. */
  billUrl?: string;
  /** The HTML a group pastes to embed the card; shown under the box on the bill page. */
  embedSnippet?: string;
  /** With no hearing set, the legislature's newest read, so the line still says when Kestrel last looked (decision 0393). */
  fallback?: { adapter: string | null; asOf: Date | string | null } | null;
}) {
  // Inside a frame on another site, a link opens a new tab rather than the frame.
  const out = card ? { target: "_blank", rel: "noopener" } : { rel: "noopener" };
  return (
    <div className="box pad weigh-in">
      <h3>How to weigh in{card ? ` on ${stateName ? `${stateName} ` : ""}${billIdentifier}` : ""}</h3>
      {closedNotice ? (
        <p className="m-0">{closedNotice}</p>
      ) : hearing ? (
        <>
          <p>
            Public hearing: {formatDate(hearing.day, { weekday: true })}, {hearing.time}
            {hearing.committeeName ? `, ${hearing.committeeName}` : ""}
            {hearing.location ? `, ${hearing.location}` : ""}.
            {hearing.status === "changed" ? " The schedule changed." : ""}
          </p>
          {close ? <p className={close.open ? undefined : "note"}>{close.phrase}</p> : null}
          {seats === null || !hearing.committeeName ? null : seats.kind === "unknown" ? (
            <p className="note">
              <Link href="/reps">Enter your address</Link> to see which of your legislators sit on the{" "}
              {committeeNoun(hearing.committeeName)}.
            </p>
          ) : seats.seats.length === 0 ? (
            <p className="note">None of your legislators sits on the {committeeNoun(hearing.committeeName)}.</p>
          ) : (
            <>
              <p className="m-0">Your legislators on the {committeeNoun(hearing.committeeName)}:</p>
              <ul>
                {seats.seats.map((s) => (
                  <li key={`${s.personId}-${s.role}`}>
                    <PersonName id={s.personId} name={s.name} party={s.party} district={s.district} />
                    {s.role !== "member" ? `, ${roleWord(s.role).toLowerCase()}` : ""}
                  </li>
                ))}
              </ul>
            </>
          )}
          {signupUrl && (close === null || close.open) ? (
            <p>
              <a className="btn primary" href={signupUrl} {...out}>
                Sign up to testify
              </a>
            </p>
          ) : signupUrl ? (
            // Past the close, the official page still takes written testimony.
            <p>
              <a href={signupUrl} {...out}>
                Official sign-in page
              </a>
            </p>
          ) : hasSignupLink ? null : (
            <p className="note">We have no testimony sign-up link on file for this legislature yet.</p>
          )}
        </>
      ) : (
        <p>No hearing scheduled.</p>
      )}
      {!closedNotice && commentUrl ? (
        <p>
          <a href={commentUrl} {...out}>
            Send a comment on the official form
          </a>
        </p>
      ) : null}
      {!closedNotice && card && billUrl ? (
        <p>
          <a href={billUrl} {...out}>
            {billIdentifier} on Kestrel
          </a>
          {", "}
          <a href={`${siteUrl()}/reps`} {...out}>
            Find your legislators
          </a>
        </p>
      ) : null}
      {!closedNotice && embedSnippet ? (
        <details className="mt-2">
          <summary className="note embed-toggle">Embed this box on your site</summary>
          <p className="note">Copy this into your page. The card updates when the hearing changes.</p>
          <textarea className="embed-code" readOnly rows={4} defaultValue={embedSnippet} aria-label="Embed code" />
        </details>
      ) : null}
      <SourceLine sources={hearing ? [hearing] : []} fallback={fallback} timeZone={timeZone} />
    </div>
  );
}

/**
 * A committee's name as the object of "sit on the": "Appropriations committee", but "House Rules
 * Committee" and "Joint Committee on Finance" as they are, so the sentence always names a committee.
 */
export function committeeNoun(name: string): string {
  return /\bcommittee\b/i.test(name) ? name : `${name} committee`;
}

/** The one sentence an adopted simple resolution's weigh-in box says (K-603), in the long date form. */
export function adoptedResolutionNotice(day: string | null | undefined): string {
  if (!day) return "This resolution was adopted and needs no further action.";
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  const date = new Date(Date.UTC(y!, m! - 1, d!)).toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: "long",
    day: "numeric",
    year: "numeric",
  });
  return `This resolution was adopted on ${date} and needs no further action.`;
}

/** The HTML a group pastes to embed the card: a framed card with a plain link for readers without frames. */
export function embedSnippet(cardUrl: string, billUrl: string, billIdentifier: string, stateName?: string): string {
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  const label = stateName ? `${stateName} ${billIdentifier}` : billIdentifier;
  return (
    `<iframe src="${esc(cardUrl)}" title="How to weigh in on ${esc(label)}" ` +
    `width="360" height="320" style="border:0;max-width:100%" loading="lazy"></iframe>\n` +
    `<p><a href="${esc(billUrl)}">How to weigh in on ${esc(label)}</a></p>`
  );
}
