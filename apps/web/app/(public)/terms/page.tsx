// The Terms of service (K-733, decision 0707). The text is Neon's, in lib/legal-copy.ts; the frame is
// components/LegalPage.tsx.
import * as route from "@/lib/route";
import { LegalPage } from "@/components/LegalPage";
import { TERMS_SECTIONS } from "@/lib/legal-copy";
import { PAGE_WIDTHS } from "@/lib/page-widths";

// Rendered per request, like /bot: SCRAPER_CONTACT_EMAIL is a Worker variable, unknown at build time.
export const dynamic = "force-dynamic";

export const metadata = { title: { absolute: "Kestrel terms of service" }, description: "The terms for using Kestrel: plans, accounts and workspaces, acceptable use, data accuracy, AI answers, billing, and liability." };

export default route.public(function TermsPage() {
  return (
    <LegalPage
      width={PAGE_WIDTHS["/terms"]}
      crumbs="Kestrel / Terms of service"
      title="Terms of service"
      sections={TERMS_SECTIONS}
      contact={process.env.SCRAPER_CONTACT_EMAIL?.trim() || undefined}
    />
  );
});
