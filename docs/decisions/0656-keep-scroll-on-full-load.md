# 0656 Keep the reader's place when a view switch ends in a full page load

- Date: 2026-12-07
- Task: K-644, extended by K-646 (2026-12-08). Builds on decision 0463 (view switches keep the
  scroll position).

## Context

View switches load the same page with a new address and keep the scroll position through Next.js's
client-side navigation (`scroll={false}`). When the client cannot use the server's page data,
Next.js falls back to a full page load. That happens to every tab opened before a deploy, because
the new build's data does not match the old build in the tab, and Kestrel deploys many times a day.
A full load starts at the top of the page, so the reader's next switch after a deploy jumped to the
top.

## Decision

A small `<head>` script (`lib/keepScroll.ts`) records, on a plain click of a link or the submit of
a GET form marked `data-keep-scroll` to the same path, the address and the scroll position in
sessionStorage. The next page load of exactly that address within 20 s, a navigation or a reload,
scrolls back there when the page is parsed and again when it has loaded, unless the reader scrolled,
tapped, or typed first. Every control that keeps the scroll position (`Segmented` unless asked to
scroll, and each `Link`, `QueryLink`, and `Form` with `scroll={false}`) carries the mark.
Next.js's skew protection for Cloudflare was not chosen: it needs every deploy kept as a preview
version and Cloudflare API credentials in the Worker, a larger change for the same effect here.

### K-646: any path, and switches made through the router

The first version recorded only a switch to the same path. A switch whose options are sibling pages
recorded nothing: in production on 2026-12-08, a tab opened before a deploy, scrolled to y=160 on
`/dashboards/districts/tx-lower`, clicked the Chamber switch's "Senate" and landed at the top of
`tx-upper`. The script now records a marked link or GET form to any address on this site, whatever
its path; the mark alone says the control switches the view in place, so a link to a different
kind of page must never carry it. Everything else is unchanged: the record, the 20 s limit, the
reload of the page the click was made on going on to the chosen address, the restore, and the stop
on the reader's input. A switch that is neither a link nor a form (the map's Bill type menu, which
calls the router) records its address through `window.__kKeepScroll(href)` (`keepScrollTo`) just
before it navigates.

## Consequence

A switch keeps its place whether it loads on the client or in full. A client-side navigation never
reads the record; the next page load drops it. A new control that keeps the scroll position must
carry `data-keep-scroll` too.
A marked control may now lead to a sibling page as well as to the same page with a new query, and a
new view switch that calls the router directly must call `keepScrollTo` itself.
