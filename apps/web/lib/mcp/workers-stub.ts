// Stands in for the Workers runtime module "cloudflare:workers" outside Workers (`next dev`,
// `next build`, tests). @cloudflare/workers-oauth-provider imports WorkerEntrypoint only to tell a
// handler class from a handler object, and Kestrel passes objects, so an empty class is enough.
export class WorkerEntrypoint {}
