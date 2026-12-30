import { callKey } from "./failures";

/** Completed operations only. A missing entry means that operation was interrupted. No keys. */
export type JournalEntry = { kind: string; input: unknown; value: unknown };
export class Journal {
  private cursor = 0;
  readonly restored: number;
  constructor(readonly entries: JournalEntry[] = [], private save: (entry: JournalEntry, index: number) => Promise<void> | void = () => {}) {
    this.restored = entries.length;
  }
  async *stream<T>(kind: string, input: unknown, work: () => AsyncGenerator<string, T, void>): AsyncGenerator<string, T, void> {
    const index = this.cursor++;
    const existing = this.entries[index];
    if (existing) {
      if (existing.kind !== kind || callKey("", existing.input) !== callKey("", input)) throw new Error("The saved turn does not match this operation.");
      return structuredClone(existing.value) as T;
    }
    const stream = work();
    let next = await stream.next();
    while (!next.done) { yield next.value; next = await stream.next(); }
    const entry = structuredClone({ kind, input, value: next.value });
    await this.save(entry, index);
    this.entries.push(entry);
    return next.value;
  }
  get replaying() { return this.cursor < this.restored; }
  async run<T>(kind: string, input: unknown, work: () => Promise<T>): Promise<T> {
    const index = this.cursor++;
    const existing = this.entries[index];
    if (existing) {
      if (existing.kind !== kind || callKey("", existing.input) !== callKey("", input)) throw new Error("The saved turn does not match this operation.");
      return structuredClone(existing.value) as T;
    }
    const value = await work();
    const entry = structuredClone({ kind, input, value });
    await this.save(entry, index);
    this.entries.push(entry);
    return value;
  }
}
