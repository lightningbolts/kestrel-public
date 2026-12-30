// One autosave queue per editor (K-324, decision 0397). Each key (a draft section) waits `delay`
// ms after its last change, then saves. A key never has two saves in flight: a change made while
// one is out waits for it and then sends only the newest text, so a slow first save can never land
// after, and overwrite, a newer second one. `flush` sends every waiting change now (unmount and
// page unload). Pure: no React, so the order can be tested with fake timers.

/** Sends one value; resolves when the server has answered. Throwing counts as an answer. */
export type Send<T> = (key: string, value: T) => Promise<unknown>;

export class SaveQueue<T> {
  private readonly latest = new Map<string, T>();
  private readonly timers = new Map<string, ReturnType<typeof setTimeout>>();
  private readonly inFlight = new Map<string, Promise<void>>();

  constructor(
    private readonly send: Send<T>,
    private readonly delay = 1000,
  ) {}

  /** Records the newest value for `key` and starts its wait again. */
  set(key: string, value: T): void {
    this.latest.set(key, value);
    this.clearTimer(key);
    this.timers.set(
      key,
      setTimeout(() => {
        this.timers.delete(key);
        void this.run(key);
      }, this.delay),
    );
  }

  /** Forgets a waiting value for `key`, such as after a conflict the user must settle first. */
  drop(key: string): void {
    this.clearTimer(key);
    this.latest.delete(key);
  }

  /** Sends every waiting value now, each after any save of the same key still in flight. */
  flush(): Promise<void> {
    const keys = [...this.latest.keys()];
    for (const k of keys) this.clearTimer(k);
    return Promise.all(keys.map((k) => this.run(k))).then(() => undefined);
  }

  /** Whether any value is waiting or in flight. */
  busy(): boolean {
    return this.latest.size > 0 || this.inFlight.size > 0;
  }

  /** Resolves when nothing is waiting or in flight. */
  async idle(): Promise<void> {
    while (this.busy()) {
      if (this.inFlight.size === 0) await this.flush();
      else await Promise.all(this.inFlight.values());
    }
  }

  private clearTimer(key: string): void {
    const t = this.timers.get(key);
    if (t !== undefined) clearTimeout(t);
    this.timers.delete(key);
  }

  private run(key: string): Promise<void> {
    const out = this.inFlight.get(key);
    // The newest value goes when the save in flight returns (see the end of `go`).
    if (out) return out;
    if (!this.latest.has(key)) return Promise.resolve();
    const value = this.latest.get(key) as T;
    this.latest.delete(key);
    const go = (async () => {
      try {
        await this.send(key, value);
      } catch {
        // The editor shows the failure; the queue only keeps the order.
      } finally {
        this.inFlight.delete(key);
      }
      // A change made while this save was out, whose wait is over, goes now.
      if (this.latest.has(key) && !this.timers.has(key)) await this.run(key);
    })();
    this.inFlight.set(key, go);
    return go;
  }
}
