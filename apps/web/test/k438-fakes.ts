// Fakes for the K-438 live sync tests (decision 0496): the Durable Object's state and the
// runtime's WebSocketPair, and a browser WebSocket wired to them. The repo has no Workers runtime in
// its tests, so these stand in for exactly the calls lib/live/hub.ts and lib/live/client.ts make.
import { WorkspaceLive, type HubSocket, type HubState } from "@/lib/live/hub";
import type { SocketLike } from "@/lib/live/client";

/** One end of a socket pair. What one end sends, the other end receives. */
export class End implements HubSocket {
  other: End | null = null;
  closed = false;
  received: string[] = [];
  onreceive: ((m: string) => void) | null = null;
  onclosed: (() => void) | null = null;
  send(message: string): void {
    if (this.closed) throw new Error("closed");
    const o = this.other!;
    if (o.closed) return;
    o.received.push(message);
    o.onreceive?.(message);
  }
  close(): void {
    if (this.closed) return;
    this.closed = true;
    this.onclosed?.();
    this.other?.close();
  }
}

export class FakePair {
  0: End;
  1: End;
  constructor() {
    this[0] = new End();
    this[1] = new End();
    this[0].other = this[1];
    this[1].other = this[0];
  }
}

/** DurableObjectState's socket calls: accepted sockets by tag, closed ones dropped. */
export class FakeState implements HubState {
  sockets: { ws: End; tags: string[] }[] = [];
  acceptWebSocket(ws: HubSocket, tags: string[] = []): void {
    this.sockets.push({ ws: ws as End, tags });
  }
  getWebSockets(tag?: string): HubSocket[] {
    return this.sockets.filter((s) => !s.ws.closed && (tag === undefined || s.tags.includes(tag))).map((s) => s.ws);
  }
}

export function installPair(): void {
  (globalThis as { WebSocketPair?: unknown }).WebSocketPair = FakePair;
}

export function newHub(): { hub: WorkspaceLive; state: FakeState } {
  installPair();
  const state = new FakeState();
  return { hub: new WorkspaceLive(state), state };
}

/** Send an envelope as an action does (lib/live/notify.ts's Durable Object sender). */
export async function notify(hub: WorkspaceLive, envelope: unknown): Promise<Response> {
  return hub.fetch(
    new Request("https://live/notify", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(envelope) }),
  );
}

/**
 * A browser WebSocket class whose sockets join `hub` with a scope, as worker.ts would after the
 * live route's checks. `down` makes new sockets fail, as a dropped network does.
 */
export function browserSocket(hub: () => WorkspaceLive, scope: { user: string; client: string | null }) {
  const net = { down: false, opened: 0, sockets: [] as FakeBrowserSocket[] };
  class FakeBrowserSocket implements SocketLike {
    onopen: ((ev: unknown) => void) | null = null;
    onmessage: ((ev: { data: unknown }) => void) | null = null;
    onclose: ((ev: unknown) => void) | null = null;
    onerror: ((ev: unknown) => void) | null = null;
    end: End | null = null;
    constructor(public url: string) {
      net.sockets.push(this);
      queueMicrotask(() => {
        if (net.down) {
          this.onerror?.({});
          this.onclose?.({ code: 1006 });
          return;
        }
        const end = hub().join(scope.user, scope.client ?? "");
        if (!(end instanceof End)) throw new Error("hub refused the socket");
        this.end = end;
        end.onreceive = (m) => this.onmessage?.({ data: m });
        end.onclosed = () => this.onclose?.({ code: 1006 });
        net.opened += 1;
        this.onopen?.({});
      });
    }
    close(): void {
      this.end?.close();
    }
    /** The network drops this socket. */
    drop(): void {
      this.end?.close();
    }
  }
  return { Socket: FakeBrowserSocket, net };
}

/** Let queued microtasks (socket opens, promise callbacks) run. */
export async function flush(): Promise<void> {
  for (let i = 0; i < 10; i++) await Promise.resolve();
}
