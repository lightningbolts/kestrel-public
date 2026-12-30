// Protected resource metadata (RFC 9728) for /mcp (decision 0157), at the well-known path and at
// its path-inserted form /.well-known/oauth-protected-resource/mcp.
import * as route from "@/lib/route";
import { serveOAuth } from "@/lib/mcp/oauth";

export const dynamic = "force-dynamic";

export const GET = route.public((request: Request) => serveOAuth(request));
export const OPTIONS = route.public((request: Request) => serveOAuth(request));
