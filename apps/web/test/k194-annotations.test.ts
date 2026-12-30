// K-194 (decision 0282): workspace notes on bill text. A note sits on a version and a printed line,
// or on the words of a change when the version prints no line numbers. Members other than client
// guests read them, editors add them and delete only their own, admins delete any, a viewer writes
// nothing, a note can name only a version of its own bill, and another workspace (direct SQL and a
// pooled connection) never sees them. Core rows are written as the superuser, standing in for the
// normalizer.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { AnnotationError, NOTE_LIMIT, addAnnotation, billAnnotations, deleteAnnotation, placeKey, quoteOf } from "@/lib/data/annotations";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let alice: { id: string };
let carol: { id: string };
let vic: { id: string };
let gina: { id: string };
let bob: { id: string };
let aliceWs: string;
let otherBillVersion: string;
let shared: Client;
const aSlug = `notes-a-${t}`;
const bSlug = `notes-b-${t}`;

async function sql<T extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query<T>(text, params)).rows;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alice");
  carol = await makeUser(t, "Carol");
  vic = await makeUser(t, "Vic");
  gina = await makeUser(t, "Gina");
  bob = await makeUser(t, "Bob");
  aliceWs = await makeWorkspace(alice.id, aSlug, "Alice firm");
  await makeWorkspace(bob.id, bSlug, "Bob firm");
  await addMember(carol.id, aliceWs, "editor");
  await addMember(vic.id, aliceWs, "viewer");
  const [client] = await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Port') returning id", [aliceWs]);
  await addMember(gina.id, aliceWs, "guest", client!.id);
  const [v] = await sql<{ id: string }>(
    `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
     values ($1, 'other', 'Introduced', 1, 'https://example.test/other.pdf') returning id`,
    [core.bills[1]!.id],
  );
  otherBillVersion = v!.id;
  shared = await webClient();
});

afterAll(async () => {
  await shared?.end();
  await sql("delete from core.bill_versions where id = $1", [otherBillVersion]);
  await cleanup(t);
});

const bill = () => core.bills[0]!.id;

describe("text annotations", () => {
  let aliceNote: string;
  let carolNote: string;

  it("lets an editor note a printed line and the words of a change", async () => {
    aliceNote = await inWorkspace(alice.id, aSlug, (tx) =>
      addAnnotation(tx, bill(), { versionId: core.versionId, at: [3, 15], quote: "the department  shall\nadopt rules" }, "Client wants this struck."),
    );
    carolNote = await inWorkspace(carol.id, aSlug, (tx) =>
      addAnnotation(tx, bill(), { versionId: core.versionId, at: null, quote: "within ninety days" }, "Check the fiscal note."),
    );
    const notes = await inWorkspace(alice.id, aSlug, (tx) => billAnnotations(tx, bill()));
    expect(notes.map((n) => [n.page, n.line, n.quote, n.body])).toEqual([
      [3, 15, "the department shall adopt rules", "Client wants this struck."],
      [null, null, "within ninety days", "Check the fiscal note."],
    ]);
    expect(notes[0]!.authorName).toMatch(/^Alice/);
    expect(placeKey(notes[0]!)).toBe(placeKey({ versionId: core.versionId, at: [3, 15], quote: null }));
    expect(placeKey(notes[1]!)).toBe(placeKey({ versionId: core.versionId, at: null, quote: "within ninety days" }));
  });

  it("refuses an empty note, one over the limit, one with no place, and a version of another bill", async () => {
    const add = (body: string, versionId = core.versionId, place: { at: [number, number] | null; quote: string | null } = { at: [1, 1], quote: null }) =>
      inWorkspace(carol.id, aSlug, (tx) => addAnnotation(tx, bill(), { versionId, ...place }, body));
    await expect(add("   ")).rejects.toThrow(AnnotationError);
    await expect(add("x".repeat(NOTE_LIMIT + 1))).rejects.toThrow(/2,000 characters/);
    await expect(add("No place", core.versionId, { at: null, quote: "  " })).rejects.toThrow(AnnotationError);
    await expect(add("Wrong bill", otherBillVersion)).rejects.toThrow(AnnotationError);
    expect(quoteOf("a".repeat(400))).toHaveLength(300);
  });

  it("lets a viewer read notes but write none, and shows a client guest none", async () => {
    const seen = await inWorkspace(vic.id, aSlug, (tx) => billAnnotations(tx, bill()));
    expect(seen).toHaveLength(2);
    expect(seen.every((n) => !n.canDelete)).toBe(true);
    await expect(
      inWorkspace(vic.id, aSlug, (tx) => addAnnotation(tx, bill(), { versionId: core.versionId, at: [1, 1], quote: null }, "Hi")),
    ).rejects.toThrow(AnnotationError);
    expect(await inWorkspace(gina.id, aSlug, (tx) => billAnnotations(tx, bill()))).toEqual([]);
    // Direct SQL as the guest: row-level security returns nothing, not just the helper.
    const raw = await asUser(gina.id, async (_db, c) => (await c.query("select id from app.text_annotations")).rowCount);
    expect(raw).toBe(0);
  });

  it("lets an editor delete only their own note, and an admin any", async () => {
    const carolSees = await inWorkspace(carol.id, aSlug, (tx) => billAnnotations(tx, bill()));
    expect(carolSees.find((n) => n.id === aliceNote)!.canDelete).toBe(false);
    expect(await inWorkspace(carol.id, aSlug, (tx) => deleteAnnotation(tx, aliceNote))).toBe(false);
    // The policy holds without the helper's role check too.
    const raw = await asUser(carol.id, async (_db, c) => (await c.query("delete from app.text_annotations where id = $1", [aliceNote])).rowCount);
    expect(raw).toBe(0);
    expect(await inWorkspace(alice.id, aSlug, (tx) => deleteAnnotation(tx, carolNote))).toBe(true);
    const left = await inWorkspace(alice.id, aSlug, (tx) => billAnnotations(tx, bill()));
    expect(left.map((n) => n.id)).toEqual([aliceNote]);
  });

  it("never shows a note to another workspace, by helper, direct SQL, or a pooled connection", async () => {
    expect(await inWorkspace(bob.id, bSlug, (tx) => billAnnotations(tx, bill()))).toEqual([]);
    const direct = await asUser(bob.id, async (_db, c) => (await c.query("select id from app.text_annotations")).rowCount);
    expect(direct).toBe(0);
    // A forged insert into Alice's workspace is refused by the policy.
    await expect(
      asUser(bob.id, (_db, c) =>
        c.query(
          `insert into app.text_annotations (workspace_id, bill_id, version_id, page, line, author_id, body)
           values ($1, $2, $3, 1, 1, $4, 'forged')`,
          [aliceWs, bill(), core.versionId, bob.id],
        ),
      ),
    ).rejects.toThrow(/row-level security/);
    // Alice then Bob on one pooled connection: Bob never sees Alice's rows.
    const first = await inWorkspace(alice.id, aSlug, (tx) => billAnnotations(tx, bill()), { client: shared });
    expect(first).toHaveLength(1);
    const second = await asUser(bob.id, async (_db, c) => (await c.query("select id from app.text_annotations")).rowCount, {
      client: shared,
    });
    expect(second).toBe(0);
    const anon = await asUser(null, async (_db, c) => (await c.query("select id from app.text_annotations")).rowCount, { client: shared });
    expect(anon).toBe(0);
  });
});
