// The public site's own navigation (design spec section 9; decisions 0789, 0598, 0055, 0047).
// "Sign in" moves a reader into the workspace app; a signed-in reader sees "Workspace" there
// instead (decision 0078). Public pages never show positions, clients, drafts, or other workspace
// data. Below 1240 px the section links move behind a Menu button (SiteMenu, decisions 0120 and 0447),
// which sits before Search (K-1083). Above 1240 px the row is
// Home · Legislators ▾ · Law ▾ · Explore ▾ · For organizations: Legislators holds Your legislators
// and People, Law holds Bills, Floor votes, Hearings, Orders, Statutes, Rules, and Lobbying, and Explore holds
// Dashboards, Connections, and Civic tools (decision 0789). The same pages sit under small headings
// in the Menu. Law's trigger links to /law (its hub page links to every section); Legislators and
// Explore are <details>/<summary> disclosures, so every destination opens with scripts off.
// Pages render whole on the server; PageLoading shows the skeleton while a scripted reader moves
// between them (0068).
import Link from "next/link";
import type { ReactNode } from "react";
import { KeyboardShortcuts, SearchButton } from "@/components/Keyboard";
import { NavGroups } from "@/components/NavGroup";
import { PUBLIC_NAV, menuSections } from "@/components/PublicNav";
import { PageLoading } from "@/components/PageLoading";
import { SiteMenu } from "@/components/SiteMenu";
import { SiteFooter } from "@/components/SiteFooter";
import { BrandMark } from "@/components/BrandMark";
import {
  SESSION_RELOAD_SCRIPT,
  WORKSPACE_ENABLED,
  headerIdentity,
} from "@/lib/workspace-slots/server";
import {
  AvatarMenu,
  HeaderCapsule,
  NotOnAccountPages,
  ShareAttribution,
} from "@/lib/workspace-slots/client";

const MENU = menuSections();

export default async function PublicLayout({ children }: { children: ReactNode }) {
  // One shared header identity (verified claims + optional app.users profile); a valid session
  // never degrades to a "?" avatar even when the account read fails (K-887, decision 0788).
  const profile = await headerIdentity();
  const signedIn = profile !== null;
  return (
    <>
      {signedIn || !SESSION_RELOAD_SCRIPT ? null : (
        <script dangerouslySetInnerHTML={{ __html: SESSION_RELOAD_SCRIPT }} />
      )}
      <header className="pub-nav">
        <nav aria-label="Public site">
          <Link href="/" className="brand">
            <BrandMark />
            Kestrel
          </Link>
          <NavGroups entries={PUBLIC_NAV} />
          {WORKSPACE_ENABLED && signedIn ? (
            <Link href="/w" className="btn link">
              Workspace
            </Link>
          ) : null}
          {/* Menu, then Search, the capsule and the avatar, so the three both sites have stay where they
              are from one site to the other (K-1083, decision 0941). */}
          <SiteMenu groups={MENU} />
          <SearchButton />
          {/* No bell and no avatar while signing in (K-927). */}
          <NotOnAccountPages instead={<HeaderCapsule user={profile?.id ?? undefined} />}>
            <HeaderCapsule unread={signedIn && profile ? profile.unread : undefined} user={profile?.id ?? undefined} />
          </NotOnAccountPages>
          {WORKSPACE_ENABLED ? (
            signedIn ? (
              <NotOnAccountPages>
                <AvatarMenu avatarUrl={profile?.avatarUrl} name={profile?.name} email={profile?.email} />
              </NotOnAccountPages>
            ) : (
              <Link href="/sign-in" className="btn link">
                Sign in
              </Link>
            )
          ) : null}
        </nav>
      </header>
      <PageLoading>{children}</PageLoading>
      <SiteFooter />
      <KeyboardShortcuts />
      <ShareAttribution />
    </>
  );
}
