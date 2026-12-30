// One legislator on "Your legislators" (design spec section 9): role, name, party and years in
// office, committees, three recent votes with marks, and contact links.
import Link from "next/link";
import type { ReactNode } from "react";
import { partyKey } from "@/lib/party";
import { districtLabel, yearsSince, type CommitteeRole, type Member, type MemberVote } from "@/lib/data/people";
import { formatDate } from "@/lib/format";
import { safeExternalUrl } from "@/lib/url";
import { OutLink } from "@/components/OutLink";
import { VoteMark } from "./Votes";

const ROLE_WORDS: Record<string, string> = {
  chair: "Chair",
  vice_chair: "Vice chair",
  ranking: "Ranking member",
  assistant_ranking: "Assistant ranking member",
  member: "Member",
};

export function roleWord(role: string): string {
  return ROLE_WORDS[role] ?? role;
}

export function phoneOf(m: Member): string | null {
  const offices = m.contact.offices ?? [];
  return (offices.find((o) => o.classification === "district")?.voice ?? offices.find((o) => o.voice)?.voice) || null;
}

export function websiteOf(m: Member): string | null {
  // The first unlabelled http or https link, encoded for the page (decision 0392).
  for (const l of m.links) if (!l.note && safeExternalUrl(l.url)) return safeExternalUrl(l.url);
  return null;
}

export function MemberCard({
  member: m,
  committees,
  votes,
  follow,
}: {
  member: Member;
  committees: CommitteeRole[];
  votes: MemberVote[];
  /** The Follow button, read per reader by the page. */
  follow?: ReactNode;
}) {
  const years = yearsSince(m.since);
  const phone = phoneOf(m);
  const site = websiteOf(m);
  // Four rows in a fixed order, each one child of the card, so a row of cards lines them up on the
  // grid's shared tracks (`grid-template-rows: subgrid`, decision 0465): the head, the committees,
  // the recent votes, then the actions, one full-width button each, in the same order on every card.
  return (
    <article className="rep-card">
      <div className="rep-head">
        <div className="role">
          {m.kind === "us-senate" ? "U.S. Senator" : m.kind === "congress" ? "U.S. Representative" : m.memberTitle}
          {m.title ? `, ${m.title}` : ""}
        </div>
        <div className="name">
          <Link href={`/people/${m.personId}`}>{m.name}</Link>
        </div>
        <p className="meta">
          {/* The party and district are spelled out, so no "(D-33)" suffix repeats them (decision 0407). */}
          <span className={partyKey(m.party)}>{m.party}</span>, {districtLabel(m)}. In office since{" "}
          {formatDate(m.since)}
          {years > 0 ? `, ${years} ${years === 1 ? "year" : "years"}` : ""}.
        </p>
      </div>
      <div className="rep-part">
        <h4>Committees</h4>
        {committees.length === 0 ? (
          <p className="note">None recorded.</p>
        ) : (
          <ul>
            {committees.slice(0, 6).map((c) => (
              <li key={c.committeeId}>
                <Link className="person-link" href={`/committees/${c.committeeId}`}>
                  {c.name}
                </Link>
                {c.role !== "member" ? <span className="note">, {roleWord(c.role).toLowerCase()}</span> : null}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="rep-part">
        <h4>Recent votes</h4>
        {votes.length === 0 ? (
          <p className="note">No votes are recorded yet.</p>
        ) : (
          <ul>
            {votes.map((v) => (
              <li key={v.voteId}>
                <VoteMark position={v.position} />{" "}
                {v.billPath ? (
                  <Link className="bill-no" href={v.billPath}>
                    {v.billIdentifier}
                  </Link>
                ) : null}{" "}
                <Link href={`/votes/${v.voteId}`}>{v.motion}</Link> <span className="note">{formatDate(v.votedOn)}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="rep-actions">
        {follow}
        {m.contact.email ? (
          <a className="btn" href={`mailto:${m.contact.email}`}>
            Email
          </a>
        ) : (
          <OutLink className="btn" href={m.contact.contact_form}>
            Official contact form
          </OutLink>
        )}
        {phone ? (
          <a className="btn" href={`tel:${phone.replace(/[^\d+]/g, "")}`}>
            Call the office, {phone}
          </a>
        ) : null}
        {site ? (
          <a className="btn" href={site} rel="noopener">
            Official website
          </a>
        ) : null}
      </div>
    </article>
  );
}
