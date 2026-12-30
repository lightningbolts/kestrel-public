// The Connections graphs through the shared cache (K-983, decision 0877). The page and its API read
// a graph with a dozen queries, and every visit ran them all again.
import type { ClientBase } from "pg";
import { billTag, sharedRead } from "@/lib/cache";
import {
  loadConnectionsGraph,
  loadFeaturedConnectionsGraph,
  type ConnectionsGraph,
  type EntityKind,
  type Scope,
} from "@/lib/data/connections";
import { lobbyReadFailed } from "@/lib/data/connectionsLobbyRules";

/** How old a graph may be when it opens; the next reader gets the refreshed one. */
const GRAPH_STALE = 6 * 60 * 60;

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/** A graph that lost a group to a failed query: shown to the reader who asked, never stored. */
class PartialGraph extends Error {
  constructor(readonly graph: ConnectionsGraph | null) {
    super("a connections query failed");
  }
}

/**
 * The loaders show what they have when one query fails or times out, and say nothing. This client
 * notes any query that failed, so such a graph is not kept for the readers after this one.
 */
function watched(client: ClientBase): { client: ClientBase; failed: () => boolean } {
  let failed = false;
  const query = async (...args: unknown[]) => {
    try {
      return await (client.query as (...a: unknown[]) => Promise<unknown>).apply(client, args);
    } catch (error) {
      failed = true;
      throw error;
    }
  };
  const seen = new Proxy(client, {
    get(target, name) {
      if (name === "query") return query;
      const value = Reflect.get(target, name, target) as unknown;
      return typeof value === "function" ? (value as (...a: unknown[]) => unknown).bind(target) : value;
    },
  });
  return { client: seen, failed: () => failed };
}

async function shared(
  key: readonly string[],
  tags: readonly string[],
  load: (client: ClientBase) => Promise<ConnectionsGraph | null>,
): Promise<ConnectionsGraph | null> {
  try {
    return await sharedRead(
      // "2": a bill's graph holds every deciding vote (K-1031), so no entry of the older shape is read.
      ["connections-2", ...key],
      async (client) => {
        const watch = watched(client);
        const graph = await load(watch.client);
        if (watch.failed() || lobbyReadFailed(watch.client)) throw new PartialGraph(graph);
        return graph;
      },
      { tags, stale: GRAPH_STALE },
    );
  } catch (error) {
    if (error instanceof PartialGraph) return error.graph;
    throw error;
  }
}

/** One record's graph. `lobbyRulesOnly`: the bill page's lobbying and rules panel (K-943). */
export function sharedConnectionsGraph(
  kind: EntityKind,
  id: string,
  scope: Scope,
  { lobbyRulesOnly = false }: { lobbyRulesOnly?: boolean } = {},
): Promise<ConnectionsGraph | null> {
  // Postgres reads a UUID in either case and purges name it in lower case: one record, one entry.
  if (UUID.test(id)) id = id.toLowerCase();
  return shared([kind, id, scope, lobbyRulesOnly ? "lobbying-rules" : "all"], kind === "bill" ? [billTag(id)] : [], (client) =>
    lobbyRulesOnly ? loadConnectionsGraph(client, kind, id, scope, { lobbyRulesOnly: true }) : loadConnectionsGraph(client, kind, id, scope),
  );
}

/** The graph /connections opens on with no record named. */
export function sharedFeaturedGraph(): Promise<ConnectionsGraph | null> {
  // "2": chosen by what the map draws (K-1035), so the bill an older rule chose is not served.
  return shared(["featured", "2"], [], (client) => loadFeaturedConnectionsGraph(client));
}
