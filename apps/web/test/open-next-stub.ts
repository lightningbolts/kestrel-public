// Stands in for .open-next/worker.js, which only the production build writes, so that a test can
// import worker.ts (K-934). A test spies on `openNext.fetch` to give the app's answer.
type Fetch = (req: Request) => Promise<Response>;
const fetch: Fetch = async () => new Response("not set", { status: 500 });
export const openNext = { fetch };
export default openNext;
