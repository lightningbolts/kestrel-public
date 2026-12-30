// K-742 Done when: one turn's result handles. A big MCP result is replaced by a handle, a row count,
// the columns, and a five-row preview whose strings keep 200 characters. A small result, or a big one
// with no row array, is returned as it is. The store keeps at most 5,000 rows a handle, 20 handles,
// and 20,000 rows a turn, and refuses more with a clear error. Nothing survives the store.
import { describe, expect, it } from "vitest";
import {
  columnsOf,
  HANDLE_BYTES,
  HandleError,
  HandleStore,
  jsonBytes,
  MAX_HANDLES,
  MAX_HANDLE_ROWS,
  MAX_TURN_BYTES,
  MAX_TURN_ROWS,
  PREVIEW_CHARS,
  PREVIEW_ROWS,
  rowArray,
} from "@/lib/assistant/handles";

const rows = (n: number, extra: Record<string, unknown> = {}) =>
  Array.from({ length: n }, (_, i) => ({ id: `b${i}`, title: `Bill ${i}`, ...extra }));

describe("row-array detection", () => {
  it("finds the first top-level array of objects under any name", () => {
    expect(rowArray({ bills: [{ id: 1 }] })).toEqual({ key: "bills", rows: [{ id: 1 }] });
    expect(rowArray({ source: "x", rows: [{ id: 1 }] })).toEqual({ key: "rows", rows: [{ id: 1 }] });
    expect(rowArray({ filings: [{ id: 1 }, { id: 2 }] })).toEqual({
      key: "filings",
      rows: [{ id: 1 }, { id: 2 }],
    });
  });

  it("takes the largest array, so a bill's few sponsors stay in view beside its many actions (K-809)", () => {
    const bill = { sponsors: rows(2), actions: rows(50), roll_calls: rows(3) };
    expect(rowArray(bill)?.key).toBe("actions");
    const shown = new HandleStore().present({ ...bill, actions: rows(50, { description: "x".repeat(200) }) }, "get_bill") as Record<string, unknown>;
    expect(shown.sponsors).toEqual(rows(2));
    expect(shown.roll_calls).toEqual(rows(3));
    expect(shown.row_count).toBe(50);
  });

  it("does not treat an empty array, a nested array, or scalars as rows", () => {
    expect(rowArray({ bills: [] })).toBeNull();
    expect(rowArray({ nested: { bills: [{ id: 1 }] } })).toBeNull();
    expect(rowArray({ tags: ["a", "b"] })).toBeNull();
    expect(rowArray({ mixed: [{ id: 1 }, "x"] })).toBeNull();
    expect(rowArray({ value: 3 })).toBeNull();
    expect(rowArray(null)).toBeNull();
    expect(rowArray([{ id: 1 }])).toBeNull();
  });

  it("lists every column in first-seen order", () => {
    expect(columnsOf([{ a: 1, b: 2 }, { b: 3, c: 4 }])).toEqual(["a", "b", "c"]);
  });
});

describe("present", () => {
  it("returns a small result unchanged, with no handle", () => {
    const store = new HandleStore();
    const result = { source: "x", bills: [{ id: "b1", title: "One" }] };
    expect(store.present(result)).toBe(result);
    expect(store.list()).toEqual([]);
    expect(store.size).toBe(0);
  });

  it("keeps a result over 4,096 bytes and shows a handle, counts, columns, and five-row preview", () => {
    const store = new HandleStore();
    const rows = Array.from({ length: 120 }, (_, i) => ({
      id: `bill-${i}`,
      title: `${"x".repeat(280)}-${i}`,
      stage: "in_committee",
    }));
    const result = { source: "https://kestrel.test/bills", bills: rows, as_of: "2027-02-01T00:00:00.000Z" };
    expect(jsonBytes(result)).toBeGreaterThan(HANDLE_BYTES);

    const seen = store.present(result, "search_bills") as {
      handle: string;
      row_count: number;
      kept: number;
      columns: string[];
      preview: Record<string, unknown>[];
      note?: string;
    };
    expect(seen.handle).toBe("r1");
    expect(seen.row_count).toBe(120);
    expect(seen.kept).toBe(120);
    expect(seen.columns).toEqual(["id", "title", "stage"]);
    expect(seen.preview).toHaveLength(PREVIEW_ROWS);
    expect(String(seen.preview[0]!.title)).toHaveLength(PREVIEW_CHARS);
    expect(seen.note).toBeUndefined();
    expect(store.has("r1")).toBe(true);
    expect(store.rows("r1")).toHaveLength(120);
    expect(store.list()).toEqual([
      {
        id: "r1",
        tool: "search_bills",
        columns: ["id", "title", "stage"],
        rowCount: 120,
        kept: 120,
        meta: { source: "https://kestrel.test/bills", as_of: "2027-02-01T00:00:00.000Z" },
        truncated: false,
      },
    ]);
  });

  it("keeps a query result's definition, capped, and as_of beside the handle", () => {
    const store = new HandleStore();
    const result = {
      columns: ["bills.identifier", "bills.title"],
      row_count: 100,
      capped: true,
      as_of: "2027-02-01T00:00:00.000Z",
      definition: "Blocked in committee means no hearing happened before the cutoff.",
      rows: Array.from({ length: 100 }, (_, i) => ({
        "bills.identifier": `HB ${i}`,
        "bills.title": `${"x".repeat(120)}-${i}`,
      })),
    };
    expect(jsonBytes(result)).toBeGreaterThan(HANDLE_BYTES);
    const seen = store.present(result, "query") as Record<string, unknown>;
    expect(seen.handle).toBe("r1");
    expect(seen.row_count).toBe(100);
    expect(seen.kept).toBe(100);
    expect(seen.capped).toBe(true);
    expect(seen.as_of).toBe(result.as_of);
    expect(seen.definition).toBe(result.definition);
    expect(seen.columns).toEqual(["bills.identifier", "bills.title"]);
    expect(seen.preview).toHaveLength(PREVIEW_ROWS);
    expect(store.list()[0]!.meta).toMatchObject({ capped: true, definition: result.definition });
    expect("rows" in store.list()[0]!).toBe(false);
  });

  it("returns a big result with no row array as it is", () => {
    const store = new HandleStore();
    const result = { source: "x", text: "y".repeat(HANDLE_BYTES + 100) };
    expect(store.present(result)).toBe(result);
    expect(store.size).toBe(0);
  });

  it("trims nested strings too, and keeps other values", () => {
    const store = new HandleStore();
    const result = {
      bills: Array.from({ length: 60 }, (_, i) => ({
        id: i,
        detail: { note: "z".repeat(500), labels: ["a".repeat(300), "short"] },
      })),
    };
    expect(jsonBytes(result)).toBeGreaterThan(HANDLE_BYTES);
    const seen = store.present(result) as { preview: { detail: { note: string; labels: string[] } }[] };
    expect(seen.preview[0]!.detail.note).toHaveLength(PREVIEW_CHARS);
    expect(seen.preview[0]!.detail.labels[0]).toHaveLength(PREVIEW_CHARS);
    expect(seen.preview[0]!.detail.labels[1]).toBe("short");
  });
});

describe("caps", () => {
  it("keeps 5,000 rows a handle and says when the tool returned more", () => {
    const store = new HandleStore();
    const handle = store.keep("get_hearings", rows(MAX_HANDLE_ROWS + 1));
    expect(handle.kept).toBe(MAX_HANDLE_ROWS);
    expect(handle.rowCount).toBe(MAX_HANDLE_ROWS + 1);
    expect(handle.truncated).toBe(true);
    expect(store.rows("r1")).toHaveLength(MAX_HANDLE_ROWS);
  });

  it("refuses the 21st handle", () => {
    const store = new HandleStore();
    for (let i = 0; i < MAX_HANDLES; i++) store.keep("search_bills", rows(1));
    expect(store.size).toBe(MAX_HANDLES);
    expect(() => store.keep("search_bills", rows(1))).toThrow(HandleError);
    expect(() => store.keep("search_bills", rows(1))).toThrow(new RegExp(`${MAX_HANDLES} result handles`));
  });

  it("refuses rows over the turn's 8 MB byte cap", () => {
    const store = new HandleStore();
    const big = () => [{ id: 1, text: "x".repeat(1024 * 1024) }];
    store.keep("search_bills", big());
    for (let i = 1; i < MAX_TURN_BYTES / (1024 * 1024) - 1; i++) store.keep("search_bills", big());
    expect(store.bytesKept).toBeGreaterThan(MAX_TURN_BYTES - 2 * 1024 * 1024);
    expect(() => store.keep("search_bills", big())).toThrow(/at most 8,388,608/);
  });

  it("refuses rows over the turn's 20,000-row cap", () => {
    const store = new HandleStore();
    for (let i = 0; i < MAX_TURN_ROWS / MAX_HANDLE_ROWS; i++) store.keep("search_bills", rows(MAX_HANDLE_ROWS));
    expect(store.rowsKept).toBe(MAX_TURN_ROWS);
    expect(() => store.keep("search_bills", rows(1))).toThrow(/at most 20,000/);
  });

  it("names handles r1, r2, ... without reusing one", () => {
    const store = new HandleStore();
    expect(store.keep("a", rows(1)).id).toBe("r1");
    expect(store.keep("b", rows(1)).id).toBe("r2");
    expect(store.keep("c", rows(1)).id).toBe("r3");
    expect(store.list().map((handle) => handle.id)).toEqual(["r1", "r2", "r3"]);
  });

  it("is a clear error to read an unknown handle", () => {
    const store = new HandleStore();
    expect(() => store.rows("r9")).toThrow(/no result handle r9/);
    expect(store.has("r9")).toBe(false);
  });
});
