// K-717: On Workers, closing a connection makes Cloudflare's socket report "This socket has been closed".
// pg ignores ECONNRESET and EPIPE while it ends a connection, but this error has no code, so pg
// re-emits it as the client's "error" event. With no listener, every page logged one per
// connection (2026-12-09: 4 to 19 per page). A client from newClient takes that error quietly
// once endClient has started closing it, and still logs, without crashing, an error before that.
import { afterEach, describe, expect, it, vi } from "vitest";
import { endClient, newClient } from "@/lib/db";

const closed = () => new TypeError("This socket has been closed.");

afterEach(() => vi.restoreAllMocks());

describe("closing a database connection", () => {
  it("takes the socket's error quietly once the client is closing", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const client = newClient("postgres://nobody@127.0.0.1:1/none");
    await endClient(client); // never connected: pg ends it at once
    expect(() => client.emit("error", closed())).not.toThrow();
    expect(logged).not.toHaveBeenCalled();
  });

  it("logs a connection error before the close, and does not throw", async () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const client = newClient("postgres://nobody@127.0.0.1:1/none");
    expect(() => client.emit("error", closed())).not.toThrow();
    expect(logged).toHaveBeenCalledTimes(1);
    await endClient(client);
  });
});
