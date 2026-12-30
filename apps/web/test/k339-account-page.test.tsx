// K-339 (decision 0411): /account is about the account. It shows who is signed in, their
// workspaces with role and plan, the "Open bills in" choice shared with the footer, their own
// alerts, and connected assistants last. A reader never sees a workspace they are not in.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { account } from "@/lib/data/account";
import { saveBillOpen } from "@/lib/data/billOpen";
import { isPublicPath } from "@/lib/route";
import { PAGE_WIDTHS } from "@/lib/page-widths";
import {
  AccountAlerts,
  AccountPreferences,
  AccountSignedIn,
  AccountWorkspaces,
} from "@/components/AccountSections";
import { addMember, admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

describe("the account page with two users and two workspaces", () => {
  const t = tag();
  let ann: { id: string; email: string };
  let ben: { id: string; email: string };
  const annSlug = `ann-ws-${t}`;
  const benSlug = `ben-ws-${t}`;
  let benWs: string;

  beforeAll(async () => {
    ann = await makeUser(t, "Ann");
    ben = await makeUser(t, "Ben");
    const annWs = await makeWorkspace(ann.id, annSlug, `Ann Group ${t}`);
    benWs = await makeWorkspace(ben.id, benSlug, `Ben Group ${t}`);
    // One alert of Ann's own in her workspace, and one of Ben's in his, which Ann must not count.
    const c = await admin();
    try {
      for (const [ws, user] of [
        [annWs, ann.id],
        [benWs, ben.id],
      ]) {
        await c.query(
          `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
           values ($1, $2, '{"bills":[]}', '{}', 'email', 'daily')`,
          [ws, user],
        );
      }
    } finally {
      await c.end();
    }
  }, 30_000);

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query(`delete from app.alert_rules where user_id in (select id from app.users where email like '%-${t}@k09.test')`);
    } finally {
      await c.end();
    }
    await cleanup(t);
  }, 30_000);

  it("shows the signed-in email and name, with Sign out", async () => {
    const a = (await account(ann.id))!;
    expect(a.email).toBe(ann.email);
    const html = renderToStaticMarkup(<AccountSignedIn account={a} />);
    expect(html).toContain("Signed in as");
    expect(html).toContain(ann.email);
    expect(html).toContain(`Ann ${t}`);
    expect(html).toMatch(/<form[^>]*action="\/auth\/sign-out"[^>]*method="post"/);
    expect(html).toContain(">Sign out<");
  });

  it("shows only the reader's own workspaces, linked, with role and plan labels", async () => {
    const a = (await account(ann.id))!;
    expect(a.workspaces.map((w) => w.slug)).toEqual([annSlug]);
    const html = renderToStaticMarkup(<AccountWorkspaces workspaces={a.workspaces} />);
    expect(html).toContain(`href="/w/${annSlug}"`);
    expect(html).toContain(`Ann Group ${t}`);
    expect(html).toContain("<td>Owner</td>");
    expect(html).toContain("<td>Free plan</td>");
    expect(html).not.toContain(benSlug);
    expect(html).not.toContain(`Ben Group ${t}`);
  });

  it("adds a workspace once the reader joins it, with that role", async () => {
    const carl = await makeUser(t, "Carl");
    expect((await account(carl.id))!.workspaces).toEqual([]);
    const empty = renderToStaticMarkup(<AccountWorkspaces workspaces={[]} />);
    expect(empty).toContain('href="/w"');
    await addMember(carl.id, benWs, "viewer");
    const html = renderToStaticMarkup(<AccountWorkspaces workspaces={(await account(carl.id))!.workspaces} />);
    expect(html).toContain(`href="/w/${benSlug}"`);
    expect(html).toContain("<td>Viewer</td>");
    expect(html).not.toContain(annSlug);
  });

  it("counts only the reader's own alerts, linked to where they are changed", async () => {
    const a = (await account(ann.id))!;
    expect(a.workspaces[0]).toMatchObject({ alertsOn: 1, alertsPaused: 0 });
    const html = renderToStaticMarkup(<AccountAlerts workspaces={a.workspaces} />);
    expect(html).toContain(`href="/w/${annSlug}/settings/alerts"`);
    expect(renderToStaticMarkup(<AccountAlerts workspaces={[]} />)).toBe("");
  });

  it("reads the same app.users.bill_open the footer switch writes", async () => {
    expect((await account(ann.id))!.billOpen).toBe("page");
    await saveBillOpen(ann.id, "panel");
    expect((await account(ann.id))!.billOpen).toBe("panel");
    await saveBillOpen(ann.id, "page");
    expect((await account(ann.id))!.billOpen).toBe("page");
  });
});

describe("the preference", () => {
  it("is the footer's own switch, so both save through saveBillOpenAction", () => {
    const html = renderToStaticMarkup(<AccountPreferences billOpen="panel" />);
    expect(html).toContain("Open bills in");
    expect(html).toContain(">Full page<");
    expect(html).toContain(">Preview<");
    const sections = read("components/AccountSections.tsx");
    expect(sections).toContain('from "@/components/BillOpenSwitch"');
    expect(read("components/SiteFooter.tsx")).toContain("<BillOpenSwitch />");
    expect(read("components/BillOpenSwitch.tsx")).toContain("saveBillOpenAction(value)");
  });
});

describe("the page", () => {
  it("puts the sections in order, with connected assistants last", () => {
    const page = read("app/account/page.tsx");
    const order = ["<AccountSignedIn", "<AccountWorkspaces", "<AccountPreferences", "<AccountAlerts", "Connected assistants"].map(
      (s) => page.indexOf(s),
    );
    expect(order.every((i) => i > 0)).toBe(true);
    expect([...order].sort((x, y) => x - y)).toEqual(order);
    expect(page).toContain('title="Account"');
    expect(page).toContain("<Toast");
  });

  it("stays a wide-frame page for signed-in members only", () => {
    expect(PAGE_WIDTHS["/account"]).toBe("wide");
    expect(isPublicPath("/account")).toBe(false);
  });
});
