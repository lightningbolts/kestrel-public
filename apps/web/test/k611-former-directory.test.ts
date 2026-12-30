// K-611 (decision 0637): the former-members filter is a semi-join on the listed role id, so the
// planner keeps a row estimate it can hash on. The old form, a.listed_role_id = r.id beside the
// a.person_id join, made it expect one row and rescan the chambers per member (3 s in production,
// over the database timeout once the page query ran too). k440-same-results checks the rows match.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const src = readFileSync(new URL("../lib/data/directory.ts", import.meta.url), "utf8");

describe("the former-members filter (K-611)", () => {
  const former = /former: `([^`]*)`/.exec(src)?.[1] ?? "";

  it("picks each former member's listed seat by a semi-join on the role id", () => {
    expect(former).toContain("r.id in (select fa.listed_role_id from ml.member_activity fa where not fa.current)");
    expect(former).toContain("r.end_date is not null");
  });

  it("does not test the joined member_activity row beside its person_id join", () => {
    expect(former).not.toMatch(/\ba\.(listed_role_id|current)\b/);
  });
});
