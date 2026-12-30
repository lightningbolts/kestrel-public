// K-607: the account menu follows the standard menu motion (decisions 0525 and 0617) and draws
// the glide highlight (decision 0516), like the bell and the Law menu.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AvatarMenu } from "@/components/AvatarMenu";

const WEB = join(__dirname, "..");
const css = readFileSync(join(WEB, "app/globals.css"), "utf8");
const src = readFileSync(join(WEB, "components/AvatarMenu.tsx"), "utf8");

describe("the account menu's motion", () => {
  it("drops in when the menu opens, not at page load", () => {
    expect(css).toContain(".avatar-menu[open] > .avatar-drop { animation: drop 120ms var(--ease); }");
    expect(css).not.toMatch(/^\.avatar-drop \{[^}]*animation:/m);
    expect(css).not.toContain("avatar-drop-in");
  });

  it("fades out before it closes, and closes at once under reduced motion", () => {
    expect(css).toContain(".avatar-menu[open] > .avatar-drop[data-closing] { animation: drop-out 120ms var(--ease) forwards; pointer-events: none; }");
    expect(src).toContain('drop.setAttribute("data-closing", "")');
    expect(src).toContain("prefers-reduced-motion: reduce");
    // A click on the avatar while open fades the menu out rather than closing it natively.
    expect(src).toContain("onClick={onTrigger}");
  });

  it("draws the glide highlight under its rows", () => {
    expect(src).toContain('useHoverGlide(ref, \'[role="menuitem"]\', ".avatar-drop-items")');
    expect(css).toMatch(/\.avatar-drop-items::before \{[^}]*var\(--glide-w, 0\)[^}]*var\(--ease\)/);
    expect(css).toContain('.avatar-drop-items[data-glide="on"]::before { opacity: 1; }');
  });

  it("still renders the whole menu in the server HTML, so it opens without scripts", () => {
    const html = renderToStaticMarkup(<AvatarMenu name="Jane Doe" email="jane@firm.test" />);
    expect(html).toMatch(/^<details class="avatar-menu">/);
    for (const label of ["Your workspaces", "Account", "Public site", "Sign out"]) expect(html).toContain(label);
  });
});
