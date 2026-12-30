// The reader's own model key (K-700, decision 0681), kept only in this browser's localStorage under
// one namespaced entry. It leaves the browser only in the X-AI-Key header of a request to Kestrel's
// own /api/ai/generate or /api/ai/test-key (client/generate.ts), never anywhere else.
import { isKeyProvider, isModelId } from "../providers/models";
import type { KeyProvider } from "../providers/types";

export const KEY_STORAGE = "kestrel.ai.key.v1";

export type SavedKey = { provider: KeyProvider; model: string; key: string };

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** The saved key, or null when there is none or it cannot be read. */
export function getKey(): SavedKey | null {
  try {
    const raw = storage()?.getItem(KEY_STORAGE);
    if (!raw) return null;
    const v = JSON.parse(raw) as Partial<SavedKey>;
    if (!isKeyProvider(v.provider) || !isModelId(v.model) || typeof v.key !== "string" || !v.key) return null;
    return { provider: v.provider, model: v.model, key: v.key };
  } catch {
    return null;
  }
}

/** Save the key on this device. False when the browser refuses storage. */
export function setKey(saved: SavedKey): boolean {
  try {
    const s = storage();
    if (!s) return false;
    s.setItem(KEY_STORAGE, JSON.stringify({ provider: saved.provider, model: saved.model, key: saved.key.trim() }));
    return true;
  } catch {
    return false;
  }
}

export function clearKey(): void {
  try {
    storage()?.removeItem(KEY_STORAGE);
  } catch {
    // Nothing saved, or storage blocked: nothing to clear.
  }
}
