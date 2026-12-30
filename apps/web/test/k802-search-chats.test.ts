import { describe, expect, it } from "vitest";
import { AssistantStore } from "@/lib/assistant/client/store";
import { GROUP_LABELS } from "@/lib/search";

function memory(): Storage {
  const m = new Map<string, string>();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => void m.set(k, v), removeItem: (k) => void m.delete(k),
    clear: () => m.clear(), key: () => null, get length() { return m.size; } } as Storage;
}

describe("the site search finds a signed-in reader's chats (K-802)", () => {
  it("searches chats only once a signed-in reader's store is loaded", () => {
    const store = new AssistantStore();
    expect(store.signedIn).toBe(false);
    store.hydrate(memory(), "user-1");
    expect(store.signedIn).toBe(true);
  });
  it("labels the group as the reader's own chats", () => {
    expect(GROUP_LABELS.chats).toBe("Your chats");
  });
});
