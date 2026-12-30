import { describe, expect, it, vi } from "vitest";
import { AssistantStore } from "@/lib/assistant/client/store";

const turn = { id: "t", question: "Question", steps: [], draft: "", answer: "", checks: null,
  running: true, stopped: false, error: null, model: "model", asOf: null };
const flush = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); };

describe("root assistant store", () => {
  it("keeps the same request alive when a view closes and reopens", async () => {
    const store = new AssistantStore();
    const chat = store.create();
    let finish!: () => void;
    const run = vi.fn(async (signal: AbortSignal) => {
      await new Promise<void>((resolve) => { finish = resolve; });
      expect(signal.aborted).toBe(false);
      store.patch(chat.id, { turns: [{ ...turn, running: false, answer: "Done" }] });
    });
    store.patch(chat.id, { turns: [{ ...turn }] });
    store.watch(chat.id);
    store.enqueue(chat.id, run);
    expect(store.status()).toBe("working");
    store.watch(null);
    expect(store.get(chat.id)?.turns[0]?.running).toBe(true);
    store.watch(chat.id);
    expect(run).toHaveBeenCalledTimes(1);
    store.watch(null);
    finish();
    await flush();
    expect(store.status()).toBe("ready");
    store.watch(chat.id);
    expect(store.status()).toBe("idle");
    expect(store.get(chat.id)?.turns[0]?.answer).toBe("Done");
  });
  it("runs two chats and queues a third, and only Stop aborts", async () => {
    const store = new AssistantStore();
    const chats = Array.from({ length: 3 }, () => store.create());
    const finishes: (() => void)[] = [];
    const signals: AbortSignal[] = [];
    for (const chat of chats) {
      store.patch(chat.id, { turns: [{ ...turn }] });
      store.enqueue(chat.id, async (signal) => {
        signals.push(signal);
        await new Promise<void>((resolve) => finishes.push(resolve));
      });
    }
    expect(signals).toHaveLength(2);
    expect(store.get(chats[2]!.id)?.queued).toBe(true);
    store.stop(chats[0]!.id);
    expect(signals[0]?.aborted).toBe(true);
    finishes[0]!();
    await flush();
    expect(signals).toHaveLength(3);
    finishes[1]!(); finishes[2]!();
    await flush();
  });
  it("restores running state immediately for the root recovery runner without storing a key", () => {
    let saved = "";
    const storage = { getItem: () => saved, setItem: (_key: string, value: string) => { saved = value; } };
    const store = new AssistantStore();
    store.hydrate(storage, "user");
    const chat = store.create();
    store.patch(chat.id, { turns: [{ ...turn, draft: "Partial" }] });
    const restored = new AssistantStore();
    restored.hydrate(storage, "user");
    expect(restored.get(chat.id)?.turns[0]).toMatchObject({ running: true, stopped: false, draft: "Partial" });
    expect(restored.get(chat.id)?.restoring).toBe(true);
    expect(restored.status()).toBe("working");
    expect(saved).not.toContain("key");
  });
});
