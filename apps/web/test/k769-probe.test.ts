// K-769: the availability probe. It reads only `LanguageModel.availability()` with the shared
// language options; it never calls `create()`, so asking whether the model exists never starts a
// download. A missing global or a throw is "unavailable", never an error.
import { afterEach, describe, expect, it, vi } from "vitest";
import { ON_DEVICE_LANGUAGE_OPTIONS, probeOnDevice } from "@/lib/assistant/client/onDeviceProbe";

afterEach(() => {
  vi.unstubAllGlobals();
});

const OPTIONS = {
  expectedInputs: [{ type: "text", languages: ["en"] }],
  expectedOutputs: [{ type: "text", languages: ["en"] }],
};

describe("the on-device availability probe", () => {
  it("is unavailable when the browser has no LanguageModel", async () => {
    await expect(probeOnDevice()).resolves.toBe("unavailable");
  });

  it("is unavailable when availability throws", async () => {
    vi.stubGlobal("LanguageModel", {
      availability: async () => {
        throw new Error("nope");
      },
    });
    await expect(probeOnDevice()).resolves.toBe("unavailable");
  });

  it("passes each of the four answers through", async () => {
    for (const answer of ["available", "downloadable", "downloading", "unavailable"] as const) {
      const availability = vi.fn(async () => answer);
      vi.stubGlobal("LanguageModel", { availability });
      await expect(probeOnDevice()).resolves.toBe(answer);
      expect(availability).toHaveBeenCalledWith(ON_DEVICE_LANGUAGE_OPTIONS);
      vi.unstubAllGlobals();
    }
  });

  it("uses the same language options the loop creates with and never calls create", async () => {
    expect(ON_DEVICE_LANGUAGE_OPTIONS).toEqual(OPTIONS);
    const create = vi.fn();
    const availability = vi.fn(async () => "downloadable");
    vi.stubGlobal("LanguageModel", { availability, create });
    await probeOnDevice();
    expect(create).not.toHaveBeenCalled();
  });
});
