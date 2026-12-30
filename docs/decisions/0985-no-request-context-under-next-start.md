# 0985 No request context under `next start`

## Context

`perRequest`, `sharedInRequest` and `shareInRequest` keep an answer for one request. They key it by the context `getCloudflareContext()` returns (decision 0826). In a Worker, OpenNext answers with the current request's own context.

`next start` is a Node process, and the user journeys run on it (K-1140). There, the first `getCloudflareContext({ async: true })`, which the first database read makes, asks wrangler for a stand-in and stores it on the global object. From then on every request in that process gets the same context. Anything kept "for this request" stayed until the server stopped, so a page could show a count or a list as it stood at an earlier request. Users were not affected, because production runs on Workers.

Decision 0826 assumed that `next start` has no context. That is true only until the first database read.

## Decision

`requestContext()` returns null when the context belongs to the whole process. The two cases are told apart by how `@opennextjs/cloudflare` stores the context: the Worker defines a getter, and Node stores a plain value. With no request context, nothing is kept and every call reads for itself, as in tests and the build.

The bindings themselves (`getCloudflareContext().env`) are read as before.

## Consequence

A page under `next start` reads some things twice in one request, as decision 0826 meant it to. Workers behave as before.

The check relies on how the package stores its context. `apps/web/test/k1218-one-request-context.test.ts` fails if an upgrade changes that.
