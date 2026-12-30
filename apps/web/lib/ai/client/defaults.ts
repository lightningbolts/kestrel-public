// The reader's default preset and on-device switch (K-702, decision 0683), kept only in this
// browser's localStorage. The AI panel (K-701) opens with the default preset and reads both keys
// with its own read-only helper; the account page /account/ai is the only writer.
//
// `kestrel.ai.defaults` holds JSON {"task","audience","length","format","language"} with the ids of
// lib/ai/presets.ts; a missing or unknown value falls back to DEFAULT_PRESET. `kestrel.ai.onDevice`
// is "1" when the reader turned Chrome's built-in model on, and absent otherwise.
import { AUDIENCES, FORMATS, LANGUAGES, LENGTHS, TASKS, type Preset } from "../presets";

export const DEFAULTS_STORAGE = "kestrel.ai.defaults";
export const ON_DEVICE_STORAGE = "kestrel.ai.onDevice";

export const DEFAULT_PRESET: Preset = {
  task: "summary",
  audience: "public",
  length: "words_100",
  format: "paragraph",
  language: "en",
};

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

function pick<K extends string>(set: Record<K, unknown>, v: unknown, fallback: K): K {
  return typeof v === "string" && Object.hasOwn(set, v) ? (v as K) : fallback;
}

/** `raw` as a preset, each missing or unknown value replaced by its default. */
export function parseDefaults(raw: unknown): Preset {
  const v = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
  return {
    task: pick(TASKS, v.task, DEFAULT_PRESET.task),
    audience: pick(AUDIENCES, v.audience, DEFAULT_PRESET.audience),
    length: pick(LENGTHS, v.length, DEFAULT_PRESET.length),
    format: pick(FORMATS, v.format, DEFAULT_PRESET.format),
    language: pick(LANGUAGES, v.language, DEFAULT_PRESET.language),
  };
}

/** The saved default preset, or DEFAULT_PRESET when there is none or it cannot be read. */
export function getDefaults(): Preset {
  try {
    const raw = storage()?.getItem(DEFAULTS_STORAGE);
    return parseDefaults(raw ? JSON.parse(raw) : null);
  } catch {
    return { ...DEFAULT_PRESET };
  }
}

/** Save the default preset on this device. False when the browser refuses storage. */
export function setDefaults(preset: Preset): boolean {
  try {
    const s = storage();
    if (!s) return false;
    s.setItem(DEFAULTS_STORAGE, JSON.stringify(parseDefaults(preset)));
    return true;
  } catch {
    return false;
  }
}

/** Whether the reader turned the on-device model on in this browser. */
export function getOnDevice(): boolean {
  try {
    return storage()?.getItem(ON_DEVICE_STORAGE) === "1";
  } catch {
    return false;
  }
}

/** Turn the on-device model on or off in this browser. False when the browser refuses storage. */
export function setOnDevice(on: boolean): boolean {
  try {
    const s = storage();
    if (!s) return false;
    if (on) s.setItem(ON_DEVICE_STORAGE, "1");
    else s.removeItem(ON_DEVICE_STORAGE);
    return true;
  } catch {
    return false;
  }
}
