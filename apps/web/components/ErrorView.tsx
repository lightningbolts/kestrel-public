"use client";
// The body of an error.tsx boundary: say that the page failed, offer to load it again, and give a
// way out: home, and inside a workspace the workspace too (K-337). The error's message stays out
// of the page; the digest lets us find it in the logs.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { PageShell } from "./PageShell";

export function ErrorView({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const slug = /^\/w\/([^/?#]+)/.exec(usePathname() ?? "")?.[1];
  return (
    <PageShell width="reading" title="This page did not load">
      <p className="lede">Something went wrong on our side while building this page.</p>
      <p className="row">
        <button className="btn primary" type="button" onClick={() => reset()}>
          Load the page again
        </button>
        {slug ? <Link href={`/w/${slug}`}>Go to workspace home</Link> : null}
        <Link href="/">Go to Kestrel home</Link>
      </p>
      {error.digest ? <p className="source">Error reference {error.digest}.</p> : null}
    </PageShell>
  );
}
