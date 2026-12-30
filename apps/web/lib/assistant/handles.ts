// Result handles for one assistant turn (K-742, decision 0713). A frontier assistant keeps a big
// tool result out of the model's context: the tool stores the rows here, and the model gets a short
// handle, the row count, the column names, and a preview. Nothing is persisted. The store belongs to
// one turn and is dropped with it.
//
// A handle is only a name for rows. `query` never reads one: handles are inputs to the next build's
// sandbox and to an answer's sources.

/** A result over this many bytes becomes a handle instead of being returned whole. */
export const HANDLE_BYTES = 4_096;
/** Rows a preview shows. */
export const PREVIEW_ROWS = 5;
/** Characters a string cell keeps in a preview. */
export const PREVIEW_CHARS = 200;
/** Rows one handle keeps. */
export const MAX_HANDLE_ROWS = 5_000;
/** Handles one turn may make. */
export const MAX_HANDLES = 20;
/** Rows all handles in one turn may keep together. */
export const MAX_TURN_ROWS = 20_000;
/** Bytes all handles in one turn may keep together, so long text cannot exhaust the Worker. */
export const MAX_TURN_BYTES = 8 * 1024 * 1024;

/** An error the assistant should show the user: a full store, or an unknown handle. */
// COPY: Neon
export class HandleError extends Error {}

export type HandleRow = Record<string, unknown>;

export type Handle = {
  /** `r1`, `r2`, ... */
  id: string;
  /** The tool that made the rows. */
  tool: string;
  /** The rows kept, at most MAX_HANDLE_ROWS. */
  rows: readonly HandleRow[];
  /** Every column name, in first-seen order. */
  columns: readonly string[];
  /** The rows the tool returned, before the per-handle cap. */
  rowCount: number;
  /** The rows kept. */
  kept: number;
  /** The tool's own metadata, kept for the turn. */
  meta: unknown;
  /** True when the tool returned more rows than one handle keeps. */
  truncated: boolean;
};

/** What `list()` reports: no rows, so a model can see its handles cheaply. */
export type HandleSummary = Omit<Handle, "rows">;

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export type RowArray = { key: string; rows: HandleRow[] };

/**
 * The first array of objects at the top level of an MCP result: `bills`, `rows`, `filings`, ...
 * An empty array is not a row array, and a nested array is never read (K-742). Its key comes back
 * so `present` can keep every other field (`definition`, `capped`, `as_of`) beside the handle.
 */
export function rowArray(result: unknown): RowArray | null {
  if (!isPlainObject(result)) return null;
  // The largest row array goes behind the handle, not the first: get_bill lists its few sponsors
  // before its 50 actions, and handling the sponsors hid them from the model (K-809).
  let found: RowArray | null = null;
  let largest = 0;
  for (const [key, value] of Object.entries(result)) {
    if (Array.isArray(value) && value.length > 0 && value.every(isPlainObject)) {
      const size = JSON.stringify(value).length;
      if (size > largest) { largest = size; found = { key, rows: value as HandleRow[] }; }
    }
  }
  return found;
}

/** Every column a row array holds, in first-seen order. */
export function columnsOf(rows: readonly HandleRow[]): string[] {
  const seen = new Set<string>();
  for (const row of rows) {
    for (const key of Object.keys(row)) seen.add(key);
  }
  return [...seen];
}

function trimmed(value: unknown): unknown {
  if (typeof value === "string") return value.length > PREVIEW_CHARS ? value.slice(0, PREVIEW_CHARS) : value;
  if (value instanceof Date) return value.toISOString();
  if (Array.isArray(value)) return value.map(trimmed);
  if (isPlainObject(value)) {
    const out: Record<string, unknown> = {};
    for (const [key, inner] of Object.entries(value)) out[key] = trimmed(inner);
    return out;
  }
  return value;
}

function previewRow(row: HandleRow): HandleRow {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(row)) out[key] = trimmed(value);
  return out;
}

/** Bytes a JSON value takes with UTF-8 encoding, as the model's context counts it. */
export function jsonBytes(value: unknown): number {
  return new TextEncoder().encode(JSON.stringify(value ?? null)).length;
}

/** What the model sees in place of a big result. */
export type HandledResult = {
  handle: string;
  row_count: number;
  kept: number;
  columns: string[];
  preview: HandleRow[];
  /** How many rows the preview holds. */
  rows_shown?: number;
  /** Present only when the tool returned more rows than one handle keeps. */
  note?: string;
  /** The tool result's other fields, such as a query's `definition`, `capped`, and `as_of`. */
  [key: string]: unknown;
};

export class HandleStore {
  private readonly handles = new Map<string, Handle>();
  private next = 1;
  private totalRows = 0;
  private totalBytes = 0;

  /**
   * Keep up to MAX_HANDLE_ROWS rows under the next `r<n>` name. A turn may hold 20 handles and
   * 20,000 rows; a call that would pass either cap is refused and keeps nothing.
   */
  keep(toolName: string, rows: readonly HandleRow[], meta: unknown = null): Handle {
    // COPY: Neon
    if (!Array.isArray(rows)) throw new HandleError("Only a list of rows can become a result handle.");
    // COPY: Neon
    if (!rows.every(isPlainObject)) throw new HandleError("Only rows of named values can become a result handle.");
    if (this.handles.size >= MAX_HANDLES) {
      // COPY: Neon
      throw new HandleError(
        `This turn already has ${MAX_HANDLES} result handles. Ask for a narrower result instead of keeping another.`,
      );
    }
    const kept = rows.slice(0, MAX_HANDLE_ROWS);
    if (this.totalRows + kept.length > MAX_TURN_ROWS) {
      // COPY: Neon
      throw new HandleError(
        `This turn already keeps ${this.totalRows.toLocaleString("en-US")} rows, and a turn keeps at most ${MAX_TURN_ROWS.toLocaleString("en-US")}. Ask for a narrower result.`,
      );
    }
    const bytes = jsonBytes(kept);
    if (this.totalBytes + bytes > MAX_TURN_BYTES) {
      // COPY: Neon
      throw new HandleError(
        `This turn already keeps ${this.totalBytes.toLocaleString("en-US")} bytes of rows, and a turn keeps at most ${MAX_TURN_BYTES.toLocaleString("en-US")}. Ask for a narrower result.`,
      );
    }
    const id = `r${this.next++}`;
    const handle: Handle = {
      id,
      tool: toolName,
      rows: kept,
      columns: columnsOf(kept),
      rowCount: rows.length,
      kept: kept.length,
      meta,
      truncated: rows.length > kept.length,
    };
    this.handles.set(id, handle);
    this.totalRows += kept.length;
    this.totalBytes += bytes;
    return handle;
  }

  /** The rows of one handle. An unknown id is a clear error, never an empty list. */
  rows(id: string): readonly HandleRow[] {
    const handle = this.handles.get(id);
    // COPY: Neon
    if (!handle) throw new HandleError(`There is no result handle ${id}.`);
    return handle.rows;
  }

  has(id: string): boolean {
    return this.handles.has(id);
  }

  /** The handles this turn holds, without their rows. */
  list(): HandleSummary[] {
    return [...this.handles.values()].map((handle) => ({
      id: handle.id,
      tool: handle.tool,
      columns: handle.columns,
      rowCount: handle.rowCount,
      kept: handle.kept,
      meta: handle.meta,
      truncated: handle.truncated,
    }));
  }

  /** Handles made so far. */
  get size(): number {
    return this.handles.size;
  }

  /** Rows kept across every handle. */
  get rowsKept(): number {
    return this.totalRows;
  }

  /** Bytes of rows kept across every handle. */
  get bytesKept(): number {
    return this.totalBytes;
  }

  /**
   * What the model sees for a tool result. A result at or under HANDLE_BYTES is returned as it is.
   * A bigger result with a row array is kept and replaced by its handle and preview. A bigger
   * result with no row array is returned as it is, because there is nothing to keep.
   *
   * `toolName` is optional so the chat loop can call `present` without knowing which tool answered;
   * it only names the handle's source.
   */
  present(result: unknown, toolName = "result"): unknown {
    const text = JSON.stringify(result ?? null);
    if (new TextEncoder().encode(text).length <= HANDLE_BYTES) return result;
    const found = rowArray(result);
    if (!found) return result;
    const rest = { ...(result as Record<string, unknown>) };
    delete rest[found.key];
    const handle = this.keep(toolName, found.rows, rest);
    const seen: HandledResult = {
      ...rest,
      handle: handle.id,
      row_count: handle.rowCount,
      kept: handle.kept,
      columns: [...handle.columns],
      preview: handle.rows.slice(0, PREVIEW_ROWS).map(previewRow),
      // Beside row_count, so a model answering from the preview can tell it holds only part (K-809).
      rows_shown: Math.min(PREVIEW_ROWS, handle.rows.length),
    };
    if (handle.truncated) {
      // COPY: Neon
      seen.note = `The tool returned ${handle.rowCount.toLocaleString("en-US")} rows; the handle keeps the first ${handle.kept.toLocaleString("en-US")}.`;
    }
    return seen;
  }
}
