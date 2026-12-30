// The one table of page widths (design spec section 4, decision 0201). A page that is not wide reads
// its <PageShell width> from here, and the loading skeleton (lib/page-loading.ts) takes the same
// width for the same route, so the frame never changes width when the page arrives. A route not
// named here is wide. test/page-loading.test.tsx fails on a literal width="..." on a PageShell.
//
// Kept free of React so the tests and the client-side skeleton can read it directly.

export type PageWidth = "wide" | "reading" | "form";

/** Routes in Next.js's own spelling: route groups dropped, dynamic segments as [name]. */
export const PAGE_WIDTHS = {
  "/account": "wide",
  /** AI models (K-702): matches /account and the rest of the site frame. */
  "/account/ai": "wide",
  "/assistant": "wide",
  "/bot": "wide",
  /** The Privacy policy and Terms of service: full site frame width. */
  "/privacy": "wide",
  /** The address form before the reader picks districts; with districts the page is wide. */
  "/reps": "reading",
  "/terms": "wide",
} as const satisfies Record<string, PageWidth>;

export type NarrowRoute = keyof typeof PAGE_WIDTHS;

/** The width of `route`, a route in the spelling above. */
export function pageWidth(route: string): PageWidth {
  return (PAGE_WIDTHS as Record<string, PageWidth>)[route] ?? "wide";
}
