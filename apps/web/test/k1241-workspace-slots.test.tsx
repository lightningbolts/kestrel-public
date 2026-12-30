import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import * as serverDefaults from "@/lib/workspace-slots/defaults";
import * as clientDefaults from "@/lib/workspace-slots/defaults-client";

const WEB = join(process.cwd());

const FORBIDDEN_IMPORT =
  /from\s+["']@\/(?:lib\/auth|lib\/data\/account|lib\/sessionReload|lib\/billing|lib\/ai|lib\/assistant|lib\/data\/follow|lib\/mcp|components\/FollowButton|components\/ShareButton|components\/ShareAttribution|components\/AvatarMenu|components\/NotOnAccountPages|components\/ai\/|components\/assistant\/)/;

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) out.push(...walk(full));
    else if (name.endsWith(".ts") || name.endsWith(".tsx")) out.push(full);
  }
  return out;
}

describe("K-1241 workspace slots (open-core boundary)", () => {
  it("open-core server defaults are safe no-ops without auth or app schema", async () => {
    expect(await serverDefaults.currentUserId()).toBeNull();
    await expect(serverDefaults.requireUserId()).rejects.toThrow(/workspace/i);
    expect(await serverDefaults.headerIdentity()).toBeNull();
    expect(serverDefaults.SESSION_RELOAD_SCRIPT).toBe("");
    expect(await serverDefaults.followProps({ kind: "bill", target: "b1" }, "/bills")).toEqual({
      kind: "bill",
      target: "b1",
      back: "/bills",
      places: null,
    });
    expect((await serverDefaults.followTargets("u1", ["p1"])).size).toBe(0);
    expect((await serverDefaults.followTargetsOn({}, "u1", ["p1"])).size).toBe(0);
    expect(serverDefaults.targetsForPerson(new Map(), "p1")).toEqual([]);
    expect(serverDefaults.honorific("upper")).toBe("Sen.");
    expect(serverDefaults.honorific("lower")).toBe("Rep.");
    expect(serverDefaults.isAskable("what bills passed?")).toBe(false);
    expect(serverDefaults.previousWithText([], { id: "v1" })).toBeNull();
    expect(serverDefaults.newestAsOf("2026-01-01")).toBeNull();
    expect(await serverDefaults.readMcpUsageToday()).toBeNull();
    expect(serverDefaults.McpUsageSlot({ usage: null })).toBeNull();
    expect(serverDefaults.WORKSPACE_ENABLED).toBe(false);
    expect(serverDefaults.AskAiSection({})).toBeNull();
  });

  it("open-core client defaults render children for shell and null for optional controls", () => {
    const html = renderToStaticMarkup(
      <clientDefaults.AssistantShell tilesUrl="https://tiles.example">
        <span>public-body</span>
      </clientDefaults.AssistantShell>,
    );
    expect(html).toBe("<span>public-body</span>");
    expect(clientDefaults.AskAboutButton({ question: "q" })).toBeNull();
    expect(clientDefaults.FollowButton({})).toBeNull();
    expect(clientDefaults.ShareButton({})).toBeNull();
    expect(clientDefaults.ShareAttribution()).toBeNull();
    expect(clientDefaults.HeaderCapsule({})).toBeNull();
    expect(clientDefaults.AvatarMenu({})).toBeNull();
    expect(
      renderToStaticMarkup(
        <clientDefaults.NotOnAccountPages instead={<span>alt</span>}>
          <span>ok</span>
        </clientDefaults.NotOnAccountPages>,
      ),
    ).toBe("<span>ok</span>");
  });

  it("open-core defaults modules import no private workspace modules", () => {
    for (const rel of [
      "lib/workspace-slots/defaults.tsx",
      "lib/workspace-slots/defaults-client.tsx",
    ]) {
      const src = readFileSync(join(WEB, rel), "utf8");
      expect(src, `${rel} must stay free of private workspace imports`).not.toMatch(FORBIDDEN_IMPORT);
    }
  });

  it("public routes and root layout route workspace dependencies through workspace-slots", () => {
    const publicFiles = [
      join(WEB, "app/layout.tsx"),
      join(WEB, "app/health/page.tsx"),
      ...walk(join(WEB, "app/(public)")).filter((p) => !p.includes("/for-organizations/")),
    ];
    const violations: string[] = [];
    for (const full of publicFiles) {
      const src = readFileSync(full, "utf8");
      if (FORBIDDEN_IMPORT.test(src)) {
        violations.push(relative(WEB, full));
      }
    }
    expect(violations).toEqual([]);
  });
});
