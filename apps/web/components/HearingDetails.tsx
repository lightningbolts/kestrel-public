// "Hearing details to reference" on a bill page with an upcoming hearing (K-940, decision 0841):
// one short block a lobbyist can copy into notes: the meeting, its room, the bill number, this
// workspace's position when there is one, and the official sign-in link. Every panel names its
// source and time; a missing room or link says so plainly instead of guessing.
import { GRADE_LABELS, type Grade } from "@kestrel/schema/positions";
import type { HearingRow } from "@/lib/data/public";
import { formatDate } from "@/lib/format";
import { OutLink } from "@/components/OutLink";
import { SourceLine } from "@/components/SourceLine";

export type HearingDetailPosition = { holder: string; grade: Grade };

export function HearingDetails({
  hearing,
  billIdentifier,
  signupUrl,
  hasSignupLink = true,
  positions,
  timeZone,
}: {
  hearing: Pick<HearingRow, "day" | "time" | "location" | "committeeName" | "chamberName" | "status" | "adapter" | "asOf">;
  billIdentifier: string;
  signupUrl: string | null;
  /** False when this legislature has no testimony sign-in link on file at all. */
  hasSignupLink?: boolean;
  /** The workspace's positions for this bill; left out on the public page, which shows none. */
  positions?: readonly HearingDetailPosition[];
  timeZone: string;
}) {
  const when = `${formatDate(hearing.day, { weekday: true })}, ${hearing.time}`;
  const meeting = [
    hearing.committeeName ?? hearing.chamberName ?? "Hearing",
    hearing.committeeName && hearing.chamberName && hearing.chamberName !== hearing.committeeName
      ? hearing.chamberName
      : null,
  ]
    .filter(Boolean)
    .join(", ");
  return (
    <div className="box pad hearing-ref">
      <h3>Hearing details to reference</h3>
      <dl className="hearing-ref-list">
        <dt>Hearing</dt>
        <dd>
          {meeting}, {when}
          {hearing.status === "changed" ? " The schedule changed." : ""}
        </dd>
        <dt>Room</dt>
        <dd>{hearing.location || "Room not posted"}</dd>
        <dt>Bill</dt>
        <dd>{billIdentifier}</dd>
        {positions !== undefined ? (
          <>
            <dt>Position</dt>
            <dd>
              {positions.length === 0 ? (
                "No position set."
              ) : (
                <ul>
                  {positions.map((p) => (
                    <li key={p.holder}>
                      {p.holder}: {GRADE_LABELS[p.grade]}
                    </li>
                  ))}
                </ul>
              )}
            </dd>
          </>
        ) : null}
        <dt>Sign in</dt>
        <dd>
          {signupUrl ? (
            <OutLink href={signupUrl}>Sign up to testify on the official page</OutLink>
          ) : hasSignupLink ? (
            "The official sign-in page is not posted for this hearing yet."
          ) : (
            "No official sign-in link is on file for this legislature yet."
          )}
        </dd>
      </dl>
      <SourceLine sources={[hearing]} timeZone={timeZone} />
    </div>
  );
}
