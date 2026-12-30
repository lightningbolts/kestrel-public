// The frame of the Privacy policy and the Terms of service (K-733, decision 0707): the reading-width
// page with its date line under the title, a contents list of anchor links, then one section per
// heading. The text is in lib/legal-copy.ts. No box and no band: sections are told apart by space,
// as on the other prose pages (decision 0447).
import { Fragment, type ReactNode } from "react";
import Link from "next/link";
import { PageShell, Section } from "@/components/PageShell";
import { LEGAL_DATE_LINE, type LegalSection } from "@/lib/legal-copy";
import type { PageWidth } from "@/lib/page-widths";
import "./LegalPage.css";

/** One line of the text: **Label.** becomes a bold lead-in and {CONTACT} the contact address. */
export function legalInline(text: string, contact: string | undefined): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|\{CONTACT\})/).map((part, i) => {
    if (part === "{CONTACT}") {
      return contact ? (
        <a key={i} href={`mailto:${contact}`}>
          {contact}
        </a>
      ) : (
        // The address is a Worker variable; without it the page points to the crawler page, which
        // names the same address, rather than inventing one.
        <Link key={i} href="/bot">
          the address on our crawler page
        </Link>
      );
    }
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

export function LegalPage({
  width,
  crumbs,
  title,
  sections,
  contact,
}: {
  width: PageWidth;
  crumbs: string;
  title: string;
  sections: LegalSection[];
  contact: string | undefined;
}) {
  return (
    <PageShell width={width} crumbs={crumbs} title={title} meta={LEGAL_DATE_LINE}>
      <div className="ac-page legal">
        <nav className="legal-toc" aria-labelledby="contents-h">
          <h2 id="contents-h">Contents</h2>
          <ol>
            {sections.map((s) => (
              <li key={s.id}>
                <a href={`#${s.id}`}>{s.title}</a>
              </li>
            ))}
          </ol>
        </nav>
        {sections.map((s) => (
          <Section key={s.id} id={s.id} title={s.title}>
            {s.blocks.map((b, i) =>
              b.kind === "p" ? (
                <p key={i}>{legalInline(b.text, contact)}</p>
              ) : (
                <ul key={i}>
                  {b.items.map((item, j) => (
                    <li key={j}>{legalInline(item, contact)}</li>
                  ))}
                </ul>
              ),
            )}
          </Section>
        ))}
      </div>
    </PageShell>
  );
}
