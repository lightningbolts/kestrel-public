// K-48: every page under the root shows a Back link before its breadcrumbs, which goes up one
// level when the reader did not come from a Kestrel page (decision 0058).
import Link from "next/link";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Crumbs, upHref } from "@/components/Crumbs";
import { More } from "@/components/More";

describe("Back link", () => {
  it("goes up to the last breadcrumb link", () => {
    const crumbs = (
      <>
        <Link href="/">Kestrel</Link> / <Link href="/bills?state=wa">Washington</Link> / HB 1634
      </>
    );
    expect(upHref(crumbs)).toBe("/bills?state=wa");
    const html = renderToStaticMarkup(<Crumbs>{crumbs}</Crumbs>);
    expect(html).toMatch(/<a class="back" href="\/bills\?state=wa" data-no-panel="true">.*Back<\/a>/);
  });

  it("goes home from a top-level page named by a plain string", () => {
    const html = renderToStaticMarkup(<Crumbs>Kestrel / Bills</Crumbs>);
    expect(html).toContain('<a class="back" href="/" data-no-panel="true">');
  });

  it("shows no Back link when the crumbs hold no link", () => {
    expect(renderToStaticMarkup(<Crumbs>Kestrel</Crumbs>)).not.toContain('class="back"');
  });

  it("is mounted once in the root layout, so in-app history is known", () => {
    const layout = readFileSync(join(__dirname, "..", "app", "layout.tsx"), "utf8");
    expect(layout).toContain("<NavWatch />");
  });
});

describe("folded lists", () => {
  it("fold under a native details element that opens without JavaScript", () => {
    const html = renderToStaticMarkup(
      <More label="Show all 37 actions">
        <p>rest</p>
      </More>,
    );
    expect(html).toBe('<details class="more"><summary>Show all 37 actions</summary><p>rest</p></details>');
  });

  it("keep the full text off the bill page, on its own page", () => {
    const dir = join(__dirname, "..", "app", "(public)", "bills", "[state]", "[session]", "[id]");
    const bill = readFileSync(join(dir, "page.tsx"), "utf8");
    expect(bill).not.toContain("<BillText");
    expect(bill).toContain("/text");
    expect(readFileSync(join(dir, "text", "page.tsx"), "utf8")).toContain("<BillText");
  });
});

describe("Back trail", () => {
  it("steps forward, back, and starts after a Kestrel referrer", async () => {
    const { step } = await import("@/components/BackLink");
    expect(step([], "/bills/wa/1", null)).toEqual(["/bills/wa/1"]);
    expect(step([], "/bills/wa/1", "/bills?state=wa")).toEqual(["/bills?state=wa", "/bills/wa/1"]);
    const t = step(["/bills", "/bills/wa/1"], "/bills/wa/1/text", null);
    expect(t).toEqual(["/bills", "/bills/wa/1", "/bills/wa/1/text"]);
    // Going back to the bill drops the text page.
    expect(step(t, "/bills/wa/1", null)).toEqual(["/bills", "/bills/wa/1"]);
    expect(step(t, "/bills/wa/1/text", null)).toBe(t);
  });

  it("keeps one page one step when only its query string changes (K-84)", async () => {
    const { step } = await import("@/components/BackLink");
    const t = ["/bills", "/bills/wa/1", "/bills/wa/1/text"];
    // A version or comparison switch replaces the text page's address on the trail.
    const v = step(t, "/bills/wa/1/text?version=a", null);
    expect(v).toEqual(["/bills", "/bills/wa/1", "/bills/wa/1/text?version=a"]);
    const w = step(v, "/bills/wa/1/text?version=a&from=b&to=c", null);
    expect(w).toEqual(["/bills", "/bills/wa/1", "/bills/wa/1/text?version=a&from=b&to=c"]);
    // Back from there is the bill page.
    expect(step(w, "/bills/wa/1", null)).toEqual(["/bills", "/bills/wa/1"]);
    // A first load whose referrer is the same page with another query starts a trail of one.
    expect(step([], "/bills/wa/1/text?version=a", "/bills/wa/1/text")).toEqual(["/bills/wa/1/text?version=a"]);
    // A filter or a tab pushes a history entry, so it is a step forward of its own.
    const f = step(["/", "/bills"], "/bills?state=wa", null);
    expect(f).toEqual(["/", "/bills", "/bills?state=wa"]);
    expect(step(f, "/bills/wa/1", null)).toEqual(["/", "/bills", "/bills?state=wa", "/bills/wa/1"]);
    expect(step(["/w/x/bills/1"], "/w/x/bills/1?tab=text", null)).toEqual(["/w/x/bills/1", "/w/x/bills/1?tab=text"]);
    // A switch on a text page reached with another query keeps that query a step of its own.
    expect(step(["/bills/wa/1/text?tab=x"], "/bills/wa/1/text?tab=x&version=a", null)).toEqual([
      "/bills/wa/1/text?tab=x&version=a",
    ]);
  });

  // The browser's history and the trail, side by side. The text page's switches replace the
  // history entry (Link replace), filters push one, and the Back link calls history.back() when
  // the trail holds two or more addresses, else goes up a level.
  async function browse() {
    const { step } = await import("@/components/BackLink");
    let history: string[] = [];
    let trail: string[] = [];
    const show = () => {
      trail = step(trail, history[history.length - 1]!, null);
    };
    return {
      push(href: string) {
        history = [...history, href];
        show();
      },
      replace(href: string) {
        history = [...history.slice(0, -1), href];
        show();
      },
      /** What the Back link does: the address it lands on, or "up" when it links up a level. */
      back(): string {
        if (trail.length < 2) return "up";
        history = history.slice(0, -1);
        show();
        return history[history.length - 1]!;
      },
      get trail() {
        return trail;
      },
      get history() {
        return history;
      },
    };
  }

  it("leaves the text page in one Back however many versions and steps were picked", async () => {
    const b = await browse();
    b.push("/bills?state=wa");
    b.push("/bills/wa/2025-26/1");
    b.push("/bills/wa/2025-26/1/text");
    for (const q of ["version=a", "version=b", "version=b&from=a&to=b", "version=b&from=b&to=c", "version=c"]) {
      b.replace(`/bills/wa/2025-26/1/text?${q}`);
    }
    expect(b.trail).toHaveLength(3);
    expect(b.history).toHaveLength(3);
    expect(b.back()).toBe("/bills/wa/2025-26/1");
    expect(b.back()).toBe("/bills?state=wa");
    expect(b.back()).toBe("up");
  });

  it("never walks off the site after switches on a page opened from outside", async () => {
    const b = await browse();
    b.push("/bills/wa/2025-26/1/text");
    b.replace("/bills/wa/2025-26/1/text?version=a");
    b.replace("/bills/wa/2025-26/1/text?from=a&to=b");
    expect(b.back()).toBe("up");
  });

  it("still brings back a list's filters from the bill opened from it", async () => {
    const b = await browse();
    b.push("/");
    b.push("/bills");
    b.push("/bills?state=wa"); // a filter change pushes a history entry
    b.push("/bills?state=wa&stage=passed");
    b.push("/bills/wa/2025-26/1");
    expect(b.back()).toBe("/bills?state=wa&stage=passed");
    // On the list, Back steps through the filter changes as the browser's back button does, and
    // the trail never claims more history than there is.
    expect(b.back()).toBe("/bills?state=wa");
    expect(b.trail.length).toBeLessThanOrEqual(b.history.length);
    expect(b.back()).toBe("/bills");
    expect(b.back()).toBe("/");
    expect(b.back()).toBe("up");
  });

  it("brings back the earlier tab of a page opened from outside (review on PR 123)", async () => {
    const b = await browse();
    b.push("/w/acme/bills/1");
    b.push("/w/acme/bills/1?tab=text"); // a tab click pushes a history entry
    expect(b.back()).toBe("/w/acme/bills/1");
    expect(b.back()).toBe("up");
  });

  it("undoes a filter on a list opened from outside", async () => {
    const b = await browse();
    b.push("/bills?state=wa");
    b.push("/bills?state=wa&stage=passed");
    expect(b.back()).toBe("/bills?state=wa");
    expect(b.back()).toBe("up");
  });

  it("uses replace for every switch on the text page", () => {
    const path = readFileSync(join(__dirname, "..", "components", "VersionPath.tsx"), "utf8");
    const diff = readFileSync(join(__dirname, "..", "components", "VersionDiff.tsx"), "utf8");
    expect(path.match(/<Link\s/g)?.length).toBe(path.match(/<Link\s+replace\b/g)?.length);
    expect(diff.match(/<Link\s/g)?.length).toBe(diff.match(/<Link\s+replace\b/g)?.length);
    expect(diff).toContain("<JumpLink");
  });
});
