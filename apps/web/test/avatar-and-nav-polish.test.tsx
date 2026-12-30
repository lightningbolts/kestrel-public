import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  usePathname: () => "/w/acme",
}));

import { avatarFromClaims } from "@/lib/supabase";
import { isValidAvatarUrl } from "@/lib/data/account";
import { UserAvatar, initialsOf } from "@/components/UserAvatar";
import { AvatarMenu } from "@/components/AvatarMenu";
import { AccountBar } from "@/components/AccountBar";

const WEB = join(import.meta.dirname, "..");

describe("Click OAuth avatar extraction and validation", () => {
  it("extracts HTTPS profile picture URLs from Click Supabase Auth claims", () => {
    expect(avatarFromClaims({ sub: "u1", user_metadata: { avatar_url: "https://cdn.joinclick.co/u1.webp" } })).toBe(
      "https://cdn.joinclick.co/u1.webp",
    );
    expect(avatarFromClaims({ sub: "u1", user_metadata: { picture: "https://lh3.googleusercontent.com/a/abc" } })).toBe(
      "https://lh3.googleusercontent.com/a/abc",
    );
    expect(avatarFromClaims({ sub: "u1", user_metadata: { avatar_url: "javascript:alert(1)" } })).toBeNull();
    expect(avatarFromClaims({ sub: "u1", user_metadata: { avatar_url: "http://insecure.example/a.png" } })).toBeNull();
    expect(avatarFromClaims({ sub: "u1" })).toBeNull();
  });

  it("validates compressed data URLs and rejects oversized or invalid values", () => {
    expect(isValidAvatarUrl("data:image/webp;base64,UklGRh4AAABXRUJQVlA4")).toBe(true);
    expect(isValidAvatarUrl("data:image/jpeg;base64,/9j/4AAQSkZJRg==")).toBe(true);
    expect(isValidAvatarUrl("https://lrgcwnmcscimkmslihxp.supabase.co/storage/v1/object/public/avatars/u1.webp")).toBe(true);
    expect(isValidAvatarUrl("data:image/svg+xml;base64,PHN2Zz4=")).toBe(false);
    expect(isValidAvatarUrl("data:image/webp;base64," + "A".repeat(100_000))).toBe(false);
  });
});

describe("UserAvatar and unified AvatarMenu", () => {
  it("computes initials cleanly and renders image when src is provided", () => {
    expect(initialsOf("Jane Doe", "jane@firm.test")).toBe("JD");
    expect(initialsOf(null, "alex@firm.test")).toBe("AL");
    const withImg = renderToStaticMarkup(<UserAvatar src="https://cdn.joinclick.co/u1.webp" name="Jane Doe" />);
    expect(withImg).toContain('src="https://cdn.joinclick.co/u1.webp"');
    expect(withImg).toContain('referrerPolicy="no-referrer"');
    const fallback = renderToStaticMarkup(<UserAvatar name="Jane Doe" />);
    expect(fallback).toContain(">JD<");
  });

  it("renders the unified avatar dropdown and workspace context in AccountBar", () => {
    const html = renderToStaticMarkup(
      <AccountBar
        unread={3}
        user="u1"
        workspaceName="Acme Lobby"
        profile={{ name: "Jane Doe", email: "jane@firm.test", avatarUrl: "https://cdn.joinclick.co/u1.webp" }}
      />,
    );
    expect(html).toContain("Acme Lobby");
    expect(html).toContain('href="/"');
    expect(html).toContain('href="/w"');
    expect(html).toContain('href="/account"');
    expect(html).toContain("Sign out");
    expect(html).toContain("Jane Doe");
    expect(html).toContain("https://cdn.joinclick.co/u1.webp");
  });

  it("renders AvatarMenu cleanly without a photo and uses useHoverGlide", () => {
    const html = renderToStaticMarkup(<AvatarMenu name="Jane Doe" email="jane@firm.test" />);
    expect(html).toContain("avatar-menu");
    expect(html).toContain("avatar-drop-items");
    expect(html).toContain("Your workspaces");
    expect(html).toContain("Account");
    expect(html).toContain("Public site");
    expect(html).toContain("Sign out");
    const src = readFileSync(join(WEB, "components/AvatarMenu.tsx"), "utf8");
    expect(src).toContain("useHoverGlide");
  });
});

describe("no post-paint double-load flicker on route transitions", () => {
  it("BackLink does not inject a post-paint page-enter fade", () => {
    const src = readFileSync(join(WEB, "components/BackLink.tsx"), "utf8");
    expect(src).not.toContain("page-enter");
  });
});
