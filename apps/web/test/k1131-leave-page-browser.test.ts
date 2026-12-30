// K-1131 (decision 0953): a reader who leaves the page as an answer arrives keeps the question and the
// answer. A real browser saves a turn and goes to another page at once; a small server that answers
// slowly, as a far one does, records what reached it.
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, beforeEach, expect, it } from "vitest";
import { launch, type Browser } from "./k433-chrome";
import { bundle } from "./k1048-frames";

const ID = "11111111-1111-4111-8111-111111111111";
let browser: Browser;
let server: Server;
let base: string;
let roles: string[] = [];
beforeAll(async () => {
  const script = await bundle(`
    import { ChatWriter } from "@/lib/assistant/client/history";
    window.leave = (thread) => {
      const checks = { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false };
      void new ChatWriter(thread).save(fetch, { question: "What moved?", answer: "HB 1000.", checks, steps: [], sources: [], provider: "anthropic", model: "m-1", mode: "byok" }, { workspaceId: null, clientId: null });
      // The answer is on screen and the save is on its way: the reader follows a link.
      setTimeout(() => { location.href = "/next"; }, 20);
    };`);
  server = createServer((req, res) => {
    if (req.method !== "POST") {
      res.setHeader("content-type", "text/html");
      return res.end(req.url === "/next" ? "<title>Next</title>" : `<title>Chat</title><script>${script.replace(/<\/script/g, "<\\/script")}</script>`);
    }
    let raw = "";
    req.on("data", (d) => { raw += d; });
    req.on("end", () => {
      const body = JSON.parse(raw) as { role?: string; messages?: { role: string }[] };
      roles.push(...(body.messages?.map((m) => m.role) ?? (body.role ? [body.role] : [])));
      setTimeout(() => { res.setHeader("content-type", "application/json"); res.end(JSON.stringify({ id: ID, saved: body.messages?.length ?? 0 })); }, 200);
    });
  });
  await new Promise<void>((up) => server.listen(0, "127.0.0.1", up));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  browser = await launch();
}, 60_000);
afterAll(() => { browser?.close(); server?.close(); });
beforeEach(() => { roles = []; });

it.each([["a new chat", null], ["a chat already saved", ID]])("saves the whole turn to %s, though the reader has gone", async (_, thread) => {
  await browser.open(`${base}/chat`);
  await browser.evaluate(`leave(${JSON.stringify(thread)})`);
  await browser.until(`document.title === "Next"`);
  await new Promise((r) => setTimeout(r, 1_000));
  expect(roles).toEqual(["user", "assistant"]);
});
