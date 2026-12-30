// Whether this browser can run Chrome's built-in model (K-769). The drawer asks this once on mount
// so a reader with no key is not shown an "Add an API key" wall when the model is already on their
// machine.
//
// This module reads availability only: it never calls `create()`, so opening the drawer never starts
// a download. It touches nothing but `globalThis.LanguageModel` and has no runtime import of
// `lib/assistant/onDevice`, so the drawer can import it statically without pulling in the loop.
export type OnDeviceAvailability = "available" | "downloadable" | "downloading" | "unavailable";

/**
 * The inputs and outputs the panels request, passed to both `availability` and `create` so the
 * state checked is the state created. The on-device loop imports this same object.
 */
export const ON_DEVICE_LANGUAGE_OPTIONS = {
  expectedInputs: [{ type: "text" as const, languages: ["en"] }],
  expectedOutputs: [{ type: "text" as const, languages: ["en"] }],
};

type ProbeApi = {
  availability(options?: Record<string, unknown>): Promise<string>;
};

/** What the browser reports, or "unavailable" when it has no model or the call fails. */
export async function probeOnDevice(): Promise<OnDeviceAvailability> {
  const api = (globalThis as { LanguageModel?: ProbeApi }).LanguageModel;
  if (!api || typeof api.availability !== "function") return "unavailable";
  try {
    const answer = await api.availability(ON_DEVICE_LANGUAGE_OPTIONS);
    return answer === "available" || answer === "downloadable" || answer === "downloading" ? answer : "unavailable";
  } catch {
    return "unavailable";
  }
}
