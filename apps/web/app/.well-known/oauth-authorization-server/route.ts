// OAuth authorization server metadata (RFC 8414) for assistants connecting to /mcp (decision 0157).
import * as route from "@/lib/route";
import { serveOAuth } from "@/lib/mcp/oauth";

export const dynamic = "force-dynamic";

export const GET = route.public((request: Request) => serveOAuth(request));
export const OPTIONS = route.public((request: Request) => serveOAuth(request));
