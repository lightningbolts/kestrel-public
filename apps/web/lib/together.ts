/**
 * Await reads started together on one connection. A failure is reported only once every sibling has
 * settled, so no read is still using the transaction when it rolls back (K-935). On a pipelined
 * connection (decision 0824) they share round trips; on any other, pg queues them in order.
 */
export async function together<const T extends readonly unknown[]>(reads: T) {
  await Promise.allSettled(reads);
  return Promise.all(reads);
}
