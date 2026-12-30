// One Durable Object per workspace (K-438, decision 0496): it holds the open tabs' WebSockets
// through the Hibernation API, so an idle socket costs nothing, and fans each notice out to the
// tabs allowed to get it. It stores nothing, reads no database, and does no other work (rule 24).
// Only worker.ts reaches it: `/connect` after the workspace route has checked the session, the
// membership and the rate limit (live.ts), and `/notify` from a server action after its commit.
import { parseEnvelope, UUID, type Audience, type Envelope, type Notice } from "./notice";

/** The parts of a WebSocket the object uses. */
export type HubSocket = { send(message: string): void; close(code?: number, reason?: string): void };

/** The parts of DurableObjectState the object uses. */
export type HubState = {
  acceptWebSocket(ws: HubSocket, tags?: string[]): void;
  getWebSockets(tag?: string): HubSocket[];
  setWebSocketAutoResponse?(pair?: unknown): void;
};

type PairCtor = new () => { 0: HubSocket; 1: HubSocket };
type AutoResponseCtor = new (request: string, response: string) => unknown;

/** Socket tags: every socket names its user, and either "members" or its guest's client. */
export const MEMBER_TAG = "m";
export const userTag = (user: string) => `u:${user}`;
export const clientTag = (client: string) => `c:${client}`;
/** The headers worker.ts passes the checked scope in; it drops any a browser sent. */
export const SCOPE_HEADERS = { user: "x-live-user", client: "x-live-client" } as const;

/** The sockets an audience reaches, each once. */
export function reach(state: Pick<HubState, "getWebSockets">, audience: Audience): HubSocket[] {
  if (audience.to === "self") return state.getWebSockets(userTag(audience.user));
  const members = state.getWebSockets(MEMBER_TAG);
  if (audience.to === "members") return members;
  return [...new Set([...members, ...state.getWebSockets(clientTag(audience.client))])];
}

/** The message a tab gets: only the notice's three fields, rebuilt here. */
export function wire(envelope: Envelope): string {
  const n: Notice = { kind: envelope.kind, ids: envelope.ids, actorTab: envelope.actorTab };
  return JSON.stringify(n);
}

export class WorkspaceLive {
  // The runtime also passes the Worker's env, which the object does not need.
  constructor(private readonly state: HubState) {
    // A tab may send "ping"; the runtime answers it without waking the object (no duration billed).
    const Auto = (globalThis as { WebSocketRequestResponsePair?: AutoResponseCtor }).WebSocketRequestResponsePair;
    if (Auto && state.setWebSocketAutoResponse) state.setWebSocketAutoResponse(new Auto("ping", "pong"));
  }

  async fetch(request: Request): Promise<Response> {
    const path = new URL(request.url).pathname;
    if (path === "/notify" && request.method === "POST") return this.notify(request);
    if (path === "/connect" && request.headers.get("upgrade")?.toLowerCase() === "websocket") return this.connect(request);
    return new Response("not found", { status: 404 });
  }

  private connect(request: Request): Response {
    const end = this.join(request.headers.get(SCOPE_HEADERS.user) ?? "", request.headers.get(SCOPE_HEADERS.client) ?? "");
    if (end === "bad scope") return new Response("bad scope", { status: 400 });
    if (!end) return new Response("no websockets here", { status: 501 });
    return new Response(null, { status: 101, webSocket: end } as ResponseInit);
  }

  /**
   * Accept one tab's socket with its scope, and return the end that goes back to the browser.
   * A client guest's socket is tagged with their client only, never as a member.
   */
  join(user: string, client: string): HubSocket | "bad scope" | null {
    if (!UUID.test(user) || (client !== "" && !UUID.test(client))) return "bad scope";
    const Pair = (globalThis as { WebSocketPair?: PairCtor }).WebSocketPair;
    if (!Pair) return null;
    const pair = new Pair();
    this.state.acceptWebSocket(pair[1], [userTag(user), client ? clientTag(client) : MEMBER_TAG]);
    return pair[0];
  }

  private async notify(request: Request): Promise<Response> {
    let raw: unknown;
    try {
      raw = await request.json();
    } catch {
      return new Response("bad notice", { status: 400 });
    }
    const envelope = parseEnvelope(raw);
    if (!envelope) return new Response("bad notice", { status: 400 });
    const message = wire(envelope);
    let sent = 0;
    for (const ws of reach(this.state, envelope.audience)) {
      try {
        ws.send(message);
        sent += 1;
      } catch {
        // A socket closing as we send; the runtime drops it.
      }
    }
    return Response.json({ sent });
  }

  /** Tabs send nothing but "ping", which the auto response answers; anything else is ignored. */
  webSocketMessage(): void {}

  webSocketClose(ws: HubSocket): void {
    try {
      ws.close(1000, "closed");
    } catch {
      // Already closed.
    }
  }

  webSocketError(ws: HubSocket): void {
    this.webSocketClose(ws);
  }
}
