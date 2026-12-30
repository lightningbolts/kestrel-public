// K-324 (decision 0397): workspace edits save reliably and nothing is removed on one click.
// - Draft autosave: two quick edits send their saves in order, one at a time, and the server
//   keeps the last text (lib/saveQueue.ts, used by DraftEditor).
// - SubmitButton is disabled while its form is pending.
// - Every destructive button opens the C-11 confirm first, and Cancel sends nothing.
// - The draft status menu shows the status the server read back; position editors keep their
//   open state per bill; the insights filters are MenuSelects; the invite page signs out first.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// The confirm's open state and the form's pending state, set by each test.
const hooks = vi.hoisted(() => ({ fake: false, open: false, setOpen: (() => {}) as (open: boolean) => void, pending: false }));
vi.mock("react", async (orig) => {
  const real = await orig<typeof import("react")>();
  return {
    ...real,
    useState: ((init: unknown) =>
      hooks.fake ? [hooks.open, hooks.setOpen] : real.useState(init)) as typeof real.useState,
    useRef: ((init: unknown) => (hooks.fake ? { current: init } : real.useRef(init))) as typeof real.useRef,
    useEffect: ((fn: () => void, deps?: unknown[]) => (hooks.fake ? undefined : real.useEffect(fn, deps))) as typeof real.useEffect,
  };
});
vi.mock("react-dom", async (orig) => ({
  ...(await orig<object>()),
  useFormStatus: () => ({ pending: hooks.pending, data: null, method: null, action: null }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/actions/workspace", () => ({ setPositionAction: async () => ({ ok: true }), removalImpactAction: async () => ({}) }));

import { ConfirmButton } from "@/components/ConfirmButton";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { SubmitButton } from "@/components/SubmitButton";
import { SaveQueue } from "@/lib/saveQueue";

const root = join(__dirname, "..");
const source = (path: string) => readFileSync(join(root, path), "utf8");

/** Every element in a tree a component returned, depth first, without rendering child components. */
function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!isValidElement(node)) return [];
  const el = node as ReactElement<Record<string, unknown>>;
  return [el, ...elements(el.props.children as ReactNode)];
}

describe("draft autosave", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  /**
   * A server like saveSection: it refuses a save whose `known` text is not the stored one (spec
   * section 16), and the first save answers slower than the second, as on a busy connection.
   */
  function server() {
    const log: { at: "start" | "end"; body: string }[] = [];
    let stored = "base";
    let known = "base";
    let open = 0;
    let most = 0;
    let call = 0;
    const send = async (_id: string, body: string) => {
      const wait = call++ === 0 ? 3000 : 100;
      open++;
      most = Math.max(most, open);
      log.push({ at: "start", body });
      const sentKnown = known;
      await new Promise((r) => setTimeout(r, wait));
      open--;
      log.push({ at: "end", body });
      if (sentKnown !== stored) return { ok: false, conflict: true };
      stored = body;
      known = body;
      return { ok: true };
    };
    return { send, log, stored: () => stored, most: () => most };
  }

  it("sends two quick edits in order, one at a time, and keeps the last text", async () => {
    const s = server();
    const queue = new SaveQueue<string>(s.send, 1000);
    queue.set("sec-1", "first edit");
    await vi.advanceTimersByTimeAsync(1000); // the first save goes, and is slow
    queue.set("sec-1", "second edit");
    await vi.advanceTimersByTimeAsync(1000); // the second's wait ends while the first is out
    expect(s.log).toEqual([{ at: "start", body: "first edit" }]);
    await vi.advanceTimersByTimeAsync(5000);
    await queue.idle();
    expect(s.log).toEqual([
      { at: "start", body: "first edit" },
      { at: "end", body: "first edit" },
      { at: "start", body: "second edit" },
      { at: "end", body: "second edit" },
    ]);
    expect(s.most()).toBe(1);
    expect(s.stored()).toBe("second edit");
  });

  it("sends only the newest of several edits made while a save is out", async () => {
    const s = server();
    const queue = new SaveQueue<string>(s.send, 1000);
    queue.set("sec-1", "a");
    await vi.advanceTimersByTimeAsync(1000);
    for (const t of ["ab", "abc", "abcd"]) {
      queue.set("sec-1", t);
      await vi.advanceTimersByTimeAsync(1000);
    }
    await vi.advanceTimersByTimeAsync(5000);
    await queue.idle();
    expect(s.log.filter((l) => l.at === "start").map((l) => l.body)).toEqual(["a", "abcd"]);
    expect(s.stored()).toBe("abcd");
  });

  it("flushes a waiting edit at once, as on unmount or page unload", async () => {
    const s = server();
    const queue = new SaveQueue<string>(s.send, 1000);
    queue.set("sec-1", "typed then closed");
    expect(queue.busy()).toBe(true);
    const done = queue.flush();
    await vi.advanceTimersByTimeAsync(3000);
    await done;
    expect(s.stored()).toBe("typed then closed");
    expect(queue.busy()).toBe(false);
  });

  it("is what DraftEditor saves through, from an effect, flushing on unmount and beforeunload", () => {
    const editor = source("components/DraftEditor.tsx");
    expect(editor).toContain("new SaveQueue<string>(");
    expect(editor).toMatch(/useEffect\(\(\) => \{\s*if \(!canEdit\) return;[\s\S]*queue\.set\(id, body\)/);
    expect(editor).toContain('window.addEventListener("beforeunload", unload)');
    expect(editor).toMatch(/return \(\) => \{\s*window\.removeEventListener\("beforeunload", unload\);\s*void queue\.flush\(\);/);
    // The old render-time save is gone.
    expect(editor).not.toContain("setTimeout(() => void flush(id, body)");
  });
});

describe("SubmitButton", () => {
  afterEach(() => {
    hooks.pending = false;
  });

  it("is disabled while its form is pending", () => {
    hooks.pending = true;
    const html = renderToStaticMarkup(<SubmitButton className="btn primary">Save</SubmitButton>);
    expect(html).toMatch(/<button[^>]*type="submit"[^>]*disabled=""/);
    expect(html).toContain('aria-busy="true"');
  });

  it("is enabled when the form is idle, unless the form disables it", () => {
    expect(renderToStaticMarkup(<SubmitButton>Save</SubmitButton>)).not.toContain("disabled");
    expect(renderToStaticMarkup(<SubmitButton disabled>Save</SubmitButton>)).toContain('disabled=""');
  });

  it("is the submit button of the workspace forms", () => {
    for (const path of [
      "app/w/[ws]/settings/page.tsx",
      "app/w/[ws]/settings/InviteForm.tsx",
      "app/w/[ws]/settings/slack/page.tsx",
      "app/w/[ws]/lists/[id]/AddBills.tsx",
      "app/w/[ws]/drafts/[id]/page.tsx",
      "app/w/[ws]/bills/[id]/NewDraftForm.tsx",
      "components/NewListForm.tsx",
      "app/w/CreateWorkspaceForm.tsx",
      "components/PositionEditor.tsx",
    ]) {
      const text = source(path).replace(/<noscript>[\s\S]*?<\/noscript>/g, "");
      expect(text, path).toContain("<SubmitButton");
      expect(text, path).not.toMatch(/<button[^>]*type="submit"/);
    }
  });
});

describe("the confirm step (C-11)", () => {
  let action: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    hooks.fake = true;
    hooks.open = false;
    hooks.setOpen = vi.fn((v: boolean) => {
      hooks.open = v;
    });
    action = vi.fn();
  });
  afterEach(() => {
    hooks.fake = false;
  });

  /** The confirm inside a form whose action is the spy, as the pages place it. */
  const render = () => elements(ConfirmButton({ action: "Remove", thing: "Pat Lee", label: "Remove Pat Lee" }));

  it("asks first: the first button cannot submit and opens the question", () => {
    // K-1051: the button sits in the box that swaps it for the question (components/Swap.tsx).
    const opener = render().find((e) => e.type === "button");
    expect(opener!.type).toBe("button");
    expect(opener!.props.type).toBe("button");
    expect(opener!.props["aria-label"]).toBe("Remove Pat Lee");
    (opener!.props.onClick as () => void)();
    expect(hooks.setOpen).toHaveBeenCalledWith(true);
    expect(action).not.toHaveBeenCalled();
  });

  it("asks in the confirm dialog, whose Cancel closes it and sends nothing", () => {
    hooks.open = true;
    const ask = render().find((e) => e.type === ConfirmDialog)!;
    expect(ask.props).toMatchObject({ title: "Remove Pat Lee?", action: "Remove" });
    (ask.props.onClose as () => void)();
    expect(hooks.setOpen).toHaveBeenLastCalledWith(false);
    expect(action).not.toHaveBeenCalled();
    // The opener stays drawn and in place under the dialog (K-1067).
    expect(render().find((e) => e.type === "button")!.props["aria-label"]).toBe("Remove Pat Lee");
  });

  it("draws the dialog with its question, a Cancel first, and the action last", () => {
    hooks.fake = false;
    const html = renderToStaticMarkup(<ConfirmDialog title="Turn off #leg-alerts?" detail="Posts stop at once." action="Turn off" onConfirm={() => {}} onClose={() => {}} />);
    expect(html).toMatch(/^<dialog class="modal confirm-dialog" role="alertdialog"/);
    expect(html).toContain(">Turn off #leg-alerts?</h2>");
    expect(html).toContain("Posts stop at once.");
    expect(html).not.toContain("cannot be undone");
    expect(html).toMatch(/<button type="button" class="btn">Cancel<\/button><button type="button" class="btn confirm-danger">Turn off<\/button>/);
  });

  it("guards every destructive button in the workspace", async () => {
    const guarded: [string, RegExp][] = [
      ["app/w/[ws]/settings/page.tsx", /<ConfirmButton action="Remove" thing=\{m\.name \?\? m\.email\}/],
      ["app/w/[ws]/settings/page.tsx", /<ConfirmButton\s+action="Revoke"\s+thing=\{`the invitation to \$\{p\.email\}`\}/],
      ["app/w/[ws]/settings/slack/page.tsx", /<ConfirmButton action="Turn off" thing=\{`#\$\{c\.channelName\}`\}/],
      ["components/BillTable.tsx", /<ConfirmButton\s+action="Remove"\s+thing=\{`\$\{r\.identifier\} from this list`\}/],
      ["app/w/[ws]/lobbying/page.tsx", /<ConfirmButton\s+action="Remove"\s+thing=\{`the entry of/],
      ["app/w/[ws]/reports/(index)/page.tsx", /<ConfirmButton action="Delete" thing=\{r\.name\}/],
    ];
    for (const [path, pattern] of guarded) expect(source(path), path).toMatch(pattern);
    for (const path of ["app/w/[ws]/settings/page.tsx", "app/w/[ws]/settings/slack/page.tsx"]) {
      expect(source(path), path).not.toMatch(/className="btn small danger" type="submit"/);
    }
    // The list table's Remove renders the question's first button, not a submit.
    hooks.fake = false;
    const { BillTable } = await import("@/components/BillTable");
    const html = renderToStaticMarkup(
      <BillTable
        ws={{ slug: "acme", canEdit: false } as never}
        rows={[{ itemId: "i1", billId: "b1", identifier: "HB 1234", title: "A bill", position: "monitor" } as never]}
        removeAction={action as never}
      />,
    );
    expect(html).toMatch(/<button type="button" class="btn small danger" aria-label="Remove HB 1234 from this list" aria-haspopup="dialog">Remove<\/button>/);
    // Without scripts (K-912, decision 0813) the only submit sits in <noscript>, behind a required box.
    expect(html.replace(/<noscript>[\s\S]*?<\/noscript>/g, "")).not.toMatch(/type="submit"[^>]*>Remove</);
    expect(html).toMatch(/<noscript>[\s\S]*type="checkbox" required=""[\s\S]*type="submit"[^>]*>Remove<[\s\S]*<\/noscript>/);
    expect(action).not.toHaveBeenCalled();
  });
});

describe("errors stay until the next submit", () => {
  it("sends a refusal back as ?error=, which the page shows as an alert", () => {
    // Since K-435 (decision 0493) the actions return an outcome, and settle() turns a refusal into
    // ?error= on the no-script landing (withNote in lib/inPlace.ts).
    const actions = source("lib/actions/workspace.ts");
    expect(actions).toContain("outcome = { error: message(error) }");
    expect(actions).toContain("note = { error: message(error) }");
    expect(source("lib/actions/slack.ts")).toContain("failed ? { error: done } : { done }");
    expect(source("lib/inPlace.ts")).toContain("error=${encodeURIComponent(outcome.error)}");
    for (const path of ["app/w/[ws]/settings/page.tsx", "app/w/[ws]/settings/slack/page.tsx", "app/w/[ws]/lists/[id]/page.tsx"]) {
      expect(source(path), path).toContain("<FormAlert message={one(query.error)} />");
    }
  });

  it("marks each action form's error as an alert", () => {
    for (const path of [
      "app/w/[ws]/settings/InviteForm.tsx",
      "app/w/[ws]/lists/[id]/AddBills.tsx",
      "app/w/[ws]/bills/[id]/NewDraftForm.tsx",
    ]) {
      expect(source(path), path).not.toMatch(/className="error">/);
      expect(source(path), path).toContain('className="error" role="alert"');
    }
  });
});

describe("guests, positions, and filters", () => {
  it("reads the saved draft status back into the menu", () => {
    expect(source("lib/data/drafts.ts")).toMatch(/where workspace_id = \$1 and id = \$2 returning status`/);
    expect(source("lib/actions/drafts.ts")).toContain("return { ok: true, label: STATUS_LABELS[saved], status: saved };");
    const menu = source("components/DraftEditor.tsx");
    expect(menu).toContain("if (r.ok && r.status) setSaved(r.status);");
    expect(menu).toContain("defaultValue={saved}");
  });

  it("signs a different account out before accepting an invitation", async () => {
    const page = source("app/invite/[token]/page.tsx");
    expect(page).toMatch(/signedIn && otherAccount \? \(\s*<form method="post" action="\/auth\/sign-out">/);
    expect(page).toContain('name="next" value={`/sign-in?redirect_url=${encodeURIComponent(here)}`}');
    const { NextRequest } = await import("next/server");
    vi.doMock("@/lib/auth", () => ({ requestAuthClient: async () => null }));
    const { POST } = await import("@/app/auth/sign-out/route");
    const post = (next: string) => {
      const body = new URLSearchParams({ next });
      return POST(
        new NextRequest("https://kestrel.test/auth/sign-out", {
          method: "POST",
          headers: { origin: "https://kestrel.test", "content-type": "application/x-www-form-urlencoded" },
          body,
        }),
      );
    };
    expect((await post("/sign-in?redirect_url=%2Finvite%2Fabc")).headers.get("location")).toBe(
      "https://kestrel.test/sign-in?redirect_url=%2Finvite%2Fabc",
    );
    for (const bad of ["https://evil.test/", "//evil.test/x", "/\\evil.test"]) {
      expect((await post(bad)).headers.get("location"), bad).toBe("https://kestrel.test/");
    }
    vi.doUnmock("@/lib/auth");
  });

  it("keeps each position editor's open state, keyed by bill and holder", () => {
    const editor = source("components/PositionEditor.tsx");
    expect(editor).toContain("onToggle: (e: SyntheticEvent<HTMLDetailsElement>) => setOpen(e.currentTarget.open)");
    expect(editor).not.toContain("<details open={state !== null && !state.ok}>");
    const bill = source("app/w/[ws]/bills/[id]/page.tsx");
    expect(bill).toContain('key={`${bill.id}:${p.clientId ?? "workspace"}`}');
  });

  it("uses MenuSelect for every insights filter", () => {
    // The legislature filter moved out of the page into its own component (K-1075).
    for (const path of ["app/w/[ws]/insights/page.tsx", "components/DashboardFilters.tsx", "components/InsightAttention.tsx"]) {
      expect(source(path), path).not.toMatch(/<select\b/);
    }
    expect(source("app/w/[ws]/insights/page.tsx")).toContain("<DashboardFilters");
    expect(source("components/DashboardFilters.tsx")).toMatch(/<MenuSelect\s+name="j"/);
    expect(source("components/InsightAttention.tsx")).toMatch(/<MenuSelect\s+name="dmap"/);
  });
});
