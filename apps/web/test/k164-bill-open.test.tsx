// K-164 (decision 0222): one click on a bill opens its full page. The side panel preview is an
// opt-in ("Open bills in: Preview"), kept in a cookie for every reader and on app.users.bill_open
// for a signed-in one. People and committees still open in the panel, modified clicks still belong
// to the browser, and the key help says what Enter does with the reader's choice.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { SidePanelFrame } from "@/components/SidePanel";
import { BillOpenSwitch } from "@/components/BillOpenSwitch";
import {
  BILL_OPEN_COOKIE,
  BILL_OPEN_DEFAULT,
  billOpenCookie,
  billOpenFromCookies,
  isBillPath,
  opensInPanel,
  parseBillOpen,
} from "@/lib/billOpen";
import { isPlainClick } from "@/lib/panel";
import { SHORTCUTS, shortcutsFor } from "@/lib/keys";
import { asUser } from "@/lib/db";
import { saveBillOpen, savedBillOpen } from "@/lib/data/billOpen";
import { admin, cleanup, makeUser, tag } from "./fixtures";

const ID = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const PUBLIC_BILL = "/bills/wa/2025-2026/hb-1001";
const WS_BILL = `/w/acme/bills/${ID}`;

describe("the default", () => {
  it("is the full page", () => {
    expect(BILL_OPEN_DEFAULT).toBe("page");
    expect(billOpenFromCookies("")).toBe("page");
    expect(billOpenFromCookies(null)).toBe("page");
  });

  it("only the exact word panel turns the preview on", () => {
    expect(parseBillOpen("panel")).toBe("panel");
    for (const v of ["page", "Panel", "", "preview", null, undefined, 1]) expect(parseBillOpen(v)).toBe("page");
  });
});

describe("the cookie", () => {
  it("reads the choice among other cookies", () => {
    expect(billOpenFromCookies(`a=1; ${BILL_OPEN_COOKIE}=panel; b=2`)).toBe("panel");
    expect(billOpenFromCookies(`${BILL_OPEN_COOKIE}=page`)).toBe("page");
    expect(billOpenFromCookies(`x${BILL_OPEN_COOKIE}=panel`)).toBe("page");
  });

  it("lasts a year on the whole site, and is Secure over HTTPS", () => {
    const c = billOpenCookie("panel", true);
    expect(c).toContain(`${BILL_OPEN_COOKIE}=panel`);
    expect(c).toContain("Path=/");
    expect(c).toContain(`Max-Age=${60 * 60 * 24 * 365}`);
    expect(c).toContain("SameSite=Lax");
    expect(c).toContain("Secure");
    expect(billOpenCookie("page", false)).not.toContain("Secure");
  });
});

describe("which plain clicks open the panel", () => {
  it.each([PUBLIC_BILL, WS_BILL])("a bill (%s) opens its full page by default", (path) => {
    expect(isBillPath(path)).toBe(true);
    expect(opensInPanel(path, "page")).toBe(false);
  });

  it.each([PUBLIC_BILL, WS_BILL])("a bill (%s) opens the preview when the reader chose it", (path) => {
    expect(opensInPanel(path, "panel")).toBe(true);
  });

  it.each([`/people/${ID}`, `/committees/${ID}`])("%s opens the panel either way", (path) => {
    expect(isBillPath(path)).toBe(false);
    expect(opensInPanel(path, "page")).toBe(true);
    expect(opensInPanel(path, "panel")).toBe(true);
  });

  it("a page the panel never shows opens neither way", () => {
    expect(opensInPanel("/bills", "panel")).toBe(false);
    expect(opensInPanel(`/votes/${ID}`, "panel")).toBe(false);
  });

  it("a modified click is never a panel click, so it opens the full page in a new tab", () => {
    const plain = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, defaultPrevented: false };
    expect(isPlainClick({ ...plain, metaKey: true })).toBe(false);
    expect(isPlainClick({ ...plain, ctrlKey: true })).toBe(false);
    expect(isPlainClick({ ...plain, button: 1 })).toBe(false);
  });
});

describe("the panel", () => {
  it("leads with Open full page, and offers to skip the preview for bills", () => {
    const html = renderToStaticMarkup(
      <SidePanelFrame href={PUBLIC_BILL} title="HB 1001" onClose={() => undefined}>
        <p>Body</p>
      </SidePanelFrame>,
    );
    expect(html).toMatch(/<a[^>]*class="btn panel-full"[^>]*href="\/bills\/wa\/2025-2026\/hb-1001"|href="\/bills\/wa\/2025-2026\/hb-1001"[^>]*class="btn panel-full"/);
    expect(html).toContain("Open full page");
    expect(html).toContain("Always open bills as a full page");
  });

  it("does not offer the bill switch on a person", () => {
    const html = renderToStaticMarkup(
      <SidePanelFrame href={`/people/${ID}`} title="A member" onClose={() => undefined}>
        <p>Body</p>
      </SidePanelFrame>,
    );
    expect(html).toContain("Open full page");
    expect(html).not.toContain("Always open bills");
  });
});

describe("the footer switch", () => {
  it("names both choices and shows Full page chosen before scripts run", () => {
    const html = renderToStaticMarkup(<BillOpenSwitch />);
    expect(html).toContain("Open bills in");
    expect(html).toMatch(/aria-pressed="true"[^>]*>Full page</);
    expect(html).toMatch(/aria-pressed="false"[^>]*>Preview</);
  });
});

describe("the key help", () => {
  it("says what Enter does with each choice", () => {
    const enter = (mode: "page" | "panel") => shortcutsFor(mode).find((s) => s.keys[0] === "Enter")!.label;
    expect(enter("page")).toContain("full page");
    expect(enter("panel")).toContain("preview");
    expect(shortcutsFor("page")).toHaveLength(SHORTCUTS.length);
  });

  it("lists Cmd Enter for a new tab", () => {
    expect(SHORTCUTS.some((s) => s.keys.includes("Cmd Enter"))).toBe(true);
  });
});

describe("the saved choice", () => {
  const t = tag();
  let ann: { id: string };
  let ben: { id: string };

  beforeAll(async () => {
    ann = await makeUser(t, "Ann");
    ben = await makeUser(t, "Ben");
  }, 30_000);

  afterAll(async () => {
    await cleanup(t);
  }, 30_000);

  it("starts as the full page and saves the preview on the reader's own row", async () => {
    expect(await savedBillOpen(ann.id)).toBe("page");
    expect(await saveBillOpen(ann.id, "panel")).toBe(true);
    expect(await savedBillOpen(ann.id)).toBe("panel");
    expect(await savedBillOpen(ben.id)).toBe("page");
    expect(await saveBillOpen(ann.id, "page")).toBe(true);
    expect(await savedBillOpen(ann.id)).toBe("page");
  });

  it("one reader cannot change another's choice", async () => {
    const changed = await asUser(ann.id, async (_db, client) => {
      const r = await client.query("update app.users set bill_open = 'panel' where id = $1", [ben.id]);
      return r.rowCount;
    });
    expect(changed).toBe(0);
    expect(await savedBillOpen(ben.id)).toBe("page");
  });

  it("the database refuses any other value", async () => {
    const c = await admin();
    try {
      await expect(c.query("update app.users set bill_open = 'drawer' where id = $1", [ann.id])).rejects.toThrow(
        /users_bill_open_check/,
      );
    } finally {
      await c.end();
    }
  });
});

describe("the loading skeleton", () => {
  it("shows for a bill link that opens its full page, using the same rule as the panel", () => {
    // No DOM in these tests: PageLoading skips only clicks the panel keeps, by the shared rule.
    const source = readFileSync(join(__dirname, "..", "components", "PageLoading.tsx"), "utf8");
    expect(source).toContain("opensInPanel(panel, currentBillOpen())");
  });
});
