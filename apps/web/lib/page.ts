// Page helpers: load a workspace for a page, and turn "no access" into a 404.
import { notFound } from "next/navigation";
import { requireUserId } from "@/lib/auth";
import { inWorkspace, NotFound, type TxOptions, type Workspace, type WorkspaceTx } from "@/lib/db";

export async function loadWorkspace<T>(
  slug: string,
  back: string,
  fn: (tx: WorkspaceTx) => Promise<T>,
  options: Pick<TxOptions, "pipeline"> = {},
): Promise<T> {
  const userId = await requireUserId(back);
  try {
    return await inWorkspace(userId, slug, fn, { ...options, readOnly: true });
  } catch (error) {
    if (error instanceof NotFound) notFound();
    throw error;
  }
}

/**
 * A workspace opened in two parts on one connection (K-1238, decision 1005): the access check and
 * `first`, which the caller waits for, and `rest`, which goes on after it returns. Both are sent in one
 * batch and answered in order, so `first` should hold single short reads: a second query of its own
 * would wait behind `rest`. An outsider still gets a 404 before anything is drawn. A failed `rest` is
 * the caller's to handle; it never fails what is already on screen.
 */
export async function openWorkspace<A, B>(
  slug: string,
  back: string,
  first: (tx: WorkspaceTx) => Promise<A>,
  rest: (tx: WorkspaceTx) => Promise<B>,
): Promise<{ ws: Workspace; first: A; rest: Promise<B> }> {
  const userId = await requireUserId(back);
  let ready!: (value: { ws: Workspace; first: A }) => void;
  const opened = new Promise<{ ws: Workspace; first: A }>((resolve) => (ready = resolve));
  const all = inWorkspace(
    userId,
    slug,
    async (tx) => {
      const now = first(tx);
      const later = rest(tx);
      later.catch(() => undefined); // `all` reports it, also when `first` fails before it
      ready({ ws: tx.ws, first: await now });
      return later;
    },
    { pipeline: true, readOnly: true },
  );
  all.catch(() => undefined);
  try {
    // `all` settles first only when the access check or `first` failed.
    return { ...(await Promise.race([opened, all.then(() => opened)])), rest: all };
  } catch (error) {
    if (error instanceof NotFound) notFound();
    throw error;
  }
}

export function one(v: string | string[] | undefined): string | undefined {
  return Array.isArray(v) ? v[0] : v;
}

