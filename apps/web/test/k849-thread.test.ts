import { expect, it, vi } from "vitest";
import { AssistantStore } from "@/lib/assistant/client/store";

it("keeps an off-page thread's saved title and pin without selecting a late response", async () => {
  const store = new AssistantStore();
  const selected = store.create();
  const thread = { id: "older", title: "Custom title", pinned: true };
  const fetcher = vi.fn(async () => Response.json({ thread, messages: [], next: null }));
  vi.stubGlobal("fetch", fetcher);
  try {
    const chat = await store.open(thread.id);
    expect(chat.saved).toMatchObject(thread);
    expect(fetcher).toHaveBeenCalledExactlyOnceWith("/api/assistant/threads/older/messages", { method: "GET" });
    expect(store.currentId).toBe(selected.id);
    store.watch(chat.id);
    expect(store.currentId).toBe(chat.id);
  } finally {
    vi.unstubAllGlobals();
  }
});
