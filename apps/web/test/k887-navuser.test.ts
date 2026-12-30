// K-887 (decision 0788): navUser retries once, then falls back to the session claims so the nav
// avatar never degrades to "?" while the session is valid, and headerIdentity resolves one shared
// identity for the public, assistant, and workspace headers.
import { beforeEach, describe, expect, it, vi } from "vitest";

const { asUser } = vi.hoisted(() => ({ asUser: vi.fn() }));
vi.mock("@/lib/db", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/db")>()),
  asUser,
}));

const { sessionProfile, hasSession, currentUserId } = vi.hoisted(() => ({
  sessionProfile: vi.fn(async () => ({ email: "ada@kestrel.test", name: "Ada Lovelace", avatarUrl: null })),
  hasSession: vi.fn(async () => true),
  currentUserId: vi.fn(async () => "user-1"),
}));
vi.mock("@/lib/auth", () => ({ sessionProfile, hasSession, currentUserId }));

import { headerIdentity, navUser } from "@/lib/data/account";

const ROW = { id: "user-1", email: "ada@kestrel.test", name: "Ada Lovelace", avatarUrl: null, unread: 3 };

beforeEach(() => {
  asUser.mockReset();
  sessionProfile.mockReset();
  sessionProfile.mockResolvedValue({ email: "ada@kestrel.test", name: "Ada Lovelace", avatarUrl: null });
  hasSession.mockReset();
  hasSession.mockResolvedValue(true);
  currentUserId.mockReset();
  currentUserId.mockResolvedValue("user-1");
});

describe("navUser", () => {
  it("reads once and returns the profile when the read succeeds", async () => {
    asUser.mockResolvedValue(ROW);
    expect(await navUser("user-1", null)).toEqual(ROW);
    expect(asUser).toHaveBeenCalledTimes(1);
    expect(sessionProfile).not.toHaveBeenCalled();
  });

  it("retries once and falls back to the session claims when the read keeps failing", async () => {
    asUser.mockRejectedValue(new Error("connection lost"));
    expect(await navUser("user-1", null)).toEqual({
      id: "user-1",
      email: "ada@kestrel.test",
      name: "Ada Lovelace",
      avatarUrl: null,
      unread: 0,
    });
    expect(asUser).toHaveBeenCalledTimes(2);
    expect(sessionProfile).toHaveBeenCalled();
  });

  it("falls back to the claims when the row is missing", async () => {
    asUser.mockResolvedValue(null);
    expect(await navUser("user-1", null)).toEqual({
      id: "user-1",
      email: "ada@kestrel.test",
      name: "Ada Lovelace",
      avatarUrl: null,
      unread: 0,
    });
    expect(asUser).toHaveBeenCalledTimes(1);
  });
});

describe("headerIdentity", () => {
  it("is null when signed out", async () => {
    hasSession.mockResolvedValue(false);
    expect(await headerIdentity()).toBeNull();
    expect(currentUserId).not.toHaveBeenCalled();
  });

  it("merges the app profile with the claims", async () => {
    asUser.mockResolvedValue({ ...ROW, name: "Ada", avatarUrl: "https://img.test/custom.png" });
    expect(await headerIdentity()).toEqual({
      id: "user-1",
      email: "ada@kestrel.test",
      name: "Ada",
      avatarUrl: "https://img.test/custom.png",
      unread: 3,
    });
  });

  it("falls back to the claims when resolving the app user throws", async () => {
    currentUserId.mockRejectedValue(new Error("account deleted"));
    expect(await headerIdentity()).toEqual({
      id: null,
      email: "ada@kestrel.test",
      name: "Ada Lovelace",
      avatarUrl: null,
      unread: 0,
    });
  });
});
