"use client";
// The last resort: the root layout itself failed, so none of the site's own parts can be used here
// (K-1081). Next.js showed a bare "Application error" line. A plain link and a plain button work
// with no other script loaded.
import "./globals.css";

export default function GlobalError({ error }: { error: Error & { digest?: string } }) {
  return (
    <html lang="en">
      <body>
        <main id="main" className="page page-reading">
          <h1>This page did not load</h1>
          <p className="lede">Part of the page did not arrive. This can happen for a few seconds while Kestrel is being updated.</p>
          <p className="row">
            <button className="btn primary" type="button" onClick={() => window.location.reload()}>
              Load the page again
            </button>
            {/* A full load on purpose: the router did not start. */}
            {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
            <a href="/">Go to Kestrel home</a>
          </p>
          {error.digest ? <p className="source">Error reference {error.digest}.</p> : null}
        </main>
      </body>
    </html>
  );
}
