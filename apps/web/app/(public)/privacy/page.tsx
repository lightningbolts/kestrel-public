// The Privacy policy (K-733, decision 0707). The text is Neon's, in lib/legal-copy.ts; the frame is
// components/LegalPage.tsx.
import * as route from "@/lib/route";
import { LegalPage } from "@/components/LegalPage";
import { PRIVACY_SECTIONS } from "@/lib/legal-copy";
import { PAGE_WIDTHS } from "@/lib/page-widths";

// Rendered per request, like /bot: SCRAPER_CONTACT_EMAIL is a Worker variable, unknown at build time.
export const dynamic = "force-dynamic";

export const metadata = { title: { absolute: "Kestrel privacy policy" }, description: "What Kestrel collects from accounts, workspaces, payments, AI and assistant use, cookies, and logs, and how long it keeps it." };

export default route.public(function PrivacyPage() {
  return (
    <LegalPage
      width={PAGE_WIDTHS["/privacy"]}
      crumbs="Kestrel / Privacy policy"
      title="Privacy policy"
      sections={PRIVACY_SECTIONS}
      contact={process.env.SCRAPER_CONTACT_EMAIL?.trim() || undefined}
    />
  );
});
