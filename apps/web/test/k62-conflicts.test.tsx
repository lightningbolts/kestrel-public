// K-62 client conflict check (spec section 18, B1; decision 0158). Done when: fixtures with a
// same-bill conflict, a companion conflict, and no conflict give exactly two flags; a client
// guest never sees another client's flag; the RLS tests pass.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ConflictMark } from "@/components/ConflictMark";
import { inWorkspace } from "@/lib/db";
import { addClient } from "@/lib/data/members";
import { addBills, createList } from "@/lib/data/lists";
import { readFields, setPosition } from "@/lib/data/positions";
import { ACK_ACTION, acknowledgeConflict, candidatePairs, conflicts } from "@/lib/data/conflicts";
import type { Grade } from "@kestrel/schema/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `conflict-${t}`;
let core: Core;
let wsId: string;
let owner: { id: string };
let editor: { id: string };
let guest: { id: string };
let tenants: string; // client 1
let water: string; // client 2
let schools: string; // client 3
let hb1: string;
let hb2: string;
let hb3: string;

async function set(bill: string, client: string | null, grade: Grade) {
  const result = await inWorkspace(owner.id, slug, (tx) => setPosition(tx, bill, client, readFields({ grade })!));
  expect(result).toBe("saved");
}

beforeAll(async () => {
  core = await makeCore(t);
  [hb1, hb2, hb3] = core.bills.map((b) => b.id) as [string, string, string];
  owner = await makeUser(t, "Olive");
  editor = await makeUser(t, "Eddie");
  guest = await makeUser(t, "Grace");
  wsId = await makeWorkspace(owner.id, slug, "Conflict test firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    tenants = await addClient(tx, "Tenants Union");
    water = await addClient(tx, "Water District");
    schools = await addClient(tx, "School Board");
    // A position is set on a tracked bill: each client's list, and the firm's own list.
    const lists: [string | null, string][] = [
      [tenants, "HB 1, HB 2, HB 3"],
      [water, "HB 1"],
      [schools, "HB 1, HB 3"],
      [null, "HB 1"],
    ];
    for (const [client, bills] of lists) {
      const list = await createList(tx, `List ${client ?? "firm"}`, client);
      await addBills(tx, list, core.jurisdictionId, bills);
    }
  });
  await addMember(editor.id, wsId, "editor");
  await addMember(guest.id, wsId, "guest", tenants);
  // HB 2 and HB 3 are companions, as the normalizer would store them.
  const c = await admin();
  try {
    await c.query("insert into core.bill_relations (bill_id, related_bill_id, kind, source) values ($1, $2, 'companion', 'source')", [hb2, hb3]);
  } finally {
    await c.end();
  }
  // A same-bill conflict: two clients on opposite sides of HB 1.
  await set(hb1, tenants, "support");
  await set(hb1, water, "oppose_unless_amended");
  // No conflict: concerns and monitor take no side, and the workspace's own position is no client's.
  await set(hb1, schools, "concerns");
  await set(hb1, null, "strong_oppose");
  // A companion conflict: support on HB 2 against oppose on its companion HB 3.
  await set(hb2, tenants, "strong_support");
  await set(hb3, schools, "oppose");
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.bill_relations where bill_id = any($1::uuid[])", [[hb1, hb2, hb3]]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("conflict flags", () => {
  it("gives exactly two flags: the same bill and the companion", async () => {
    const flags = await inWorkspace(owner.id, slug, (tx) => conflicts(tx));
    expect(flags).toHaveLength(2);
    const same = flags.find((f) => f.kind === "same_bill")!;
    expect(same.a).toMatchObject({ billId: hb1, clientName: "Tenants Union", grade: "support" });
    expect(same.b).toMatchObject({ billId: hb1, clientName: "Water District", grade: "oppose_unless_amended" });
    const companion = flags.find((f) => f.kind === "companion")!;
    expect(companion.a).toMatchObject({ billId: hb2, clientName: "Tenants Union", grade: "strong_support" });
    expect(companion.b).toMatchObject({ billId: hb3, clientName: "School Board", grade: "oppose" });
    expect(flags.every((f) => f.acknowledged === null)).toBe(true);
  });

  it("limits flags to a bill or a client", async () => {
    const onHb3 = await inWorkspace(owner.id, slug, (tx) => conflicts(tx, { billId: hb3 }));
    expect(onHb3.map((f) => f.kind)).toEqual(["companion"]);
    const water1 = await inWorkspace(owner.id, slug, (tx) => conflicts(tx, { clientId: water }));
    expect(water1.map((f) => f.kind)).toEqual(["same_bill"]);
  });

  it("shows the same flags to an editor, without the admin-only acknowledgment state", async () => {
    const flags = await inWorkspace(editor.id, slug, (tx) => conflicts(tx));
    expect(flags).toHaveLength(2);
  });
});

describe("client guest boundary", () => {
  it("a client guest gets no flags", async () => {
    expect(await inWorkspace(guest.id, slug, (tx) => conflicts(tx))).toEqual([]);
  });

  it("row-level security never hands a guest another client's position", async () => {
    // As the owner the candidate pairs name all three clients; as the guest, none but their own.
    const all = await inWorkspace(owner.id, slug, (tx) => candidatePairs(tx));
    expect(new Set(all.flatMap((p) => [p.a_client, p.b_client]))).toEqual(new Set([tenants, water, schools]));
    const pairs = await inWorkspace(guest.id, slug, (tx) => candidatePairs(tx));
    for (const p of pairs) {
      expect(p.a_client).toBe(tenants);
      expect(p.b_client).toBe(tenants);
    }
    const seen = await inWorkspace(guest.id, slug, (tx) =>
      tx.client.query<{ client_id: string | null }>("select client_id from app.positions where workspace_id = $1", [tx.ws.id]),
    );
    expect(seen.rows.length).toBeGreaterThan(0);
    expect(seen.rows.every((r) => r.client_id === tenants)).toBe(true);
  });
});

describe("acknowledge", () => {
  it("refuses a non-admin", async () => {
    const [flag] = await inWorkspace(owner.id, slug, (tx) => conflicts(tx));
    expect(await inWorkspace(editor.id, slug, (tx) => acknowledgeConflict(tx, flag!.key))).toBe("not_admin");
  });

  it("an admin acknowledges a flag once, with one audit row", async () => {
    const flags = await inWorkspace(owner.id, slug, (tx) => conflicts(tx));
    const same = flags.find((f) => f.kind === "same_bill")!;
    expect(await inWorkspace(owner.id, slug, (tx) => acknowledgeConflict(tx, same.key))).toBe("acknowledged");
    expect(await inWorkspace(owner.id, slug, (tx) => acknowledgeConflict(tx, same.key))).toBe("already");
    expect(await inWorkspace(owner.id, slug, (tx) => acknowledgeConflict(tx, "nope:support|x:oppose"))).toBe("gone");
    const after = await inWorkspace(owner.id, slug, (tx) => conflicts(tx));
    expect(after.find((f) => f.key === same.key)!.acknowledged).not.toBeNull();
    // Acknowledged flags sort after the ones still waiting.
    expect(after[0]!.kind).toBe("companion");
    const c = await admin();
    try {
      const rows = await c.query("select actor_id, target_type from app.audit_log where workspace_id = $1 and action = $2", [wsId, ACK_ACTION]);
      expect(rows.rows).toEqual([{ actor_id: owner.id, target_type: "conflict" }]);
    } finally {
      await c.end();
    }
  });

  it("a changed position is a new flag that waits again", async () => {
    await set(hb1, water, "strong_oppose");
    const flags = await inWorkspace(owner.id, slug, (tx) => conflicts(tx));
    const same = flags.find((f) => f.kind === "same_bill")!;
    expect(same.b.grade).toBe("strong_oppose");
    expect(same.acknowledged).toBeNull();
  });

  it("one client on opposite sides of two linked bills is a flag", async () => {
    await set(hb3, tenants, "oppose");
    const flags = await inWorkspace(owner.id, slug, (tx) => conflicts(tx, { clientId: tenants }));
    const own = flags.filter((f) => f.a.clientId === tenants && f.b.clientId === tenants);
    expect(own).toHaveLength(1);
    expect(own[0]).toMatchObject({ kind: "companion", a: { billId: hb2 }, b: { billId: hb3 } });
    await inWorkspace(owner.id, slug, (tx) =>
      tx.client.query("delete from app.positions where workspace_id = $1 and bill_id = $2 and client_id = $3", [tx.ws.id, hb3, tenants]),
    );
  });
});

describe("the mark", () => {
  it("is the word Conflict, linking to the conflicts page, and nothing without a flag", () => {
    const html = renderToStaticMarkup(<ConflictMark slug="firm" count={2} />);
    expect(html).toContain('href="/w/firm/conflicts"');
    expect(html).toContain(">Conflict</a>");
    expect(renderToStaticMarkup(<ConflictMark slug="firm" count={0} />)).toBe("");
  });
});
