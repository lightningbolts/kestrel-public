// The rulemakings on a list, beside its bills (K-944, decision 0845): owner, position, and note,
// and the rulemakings whose filings name a bill on the list. Plain forms that work without
// scripts. Nothing shows when the list has neither.
import Link from "next/link";
import { ConfirmButton } from "./ConfirmButton";
import { SourceLine } from "@/components/SourceLine";
import { MenuSelect } from "@/components/MenuSelect";
import { GRADES, GRADE_LABELS } from "@kestrel/schema/positions";
import { addListRuleAction, removeListRuleAction, updateListRuleAction } from "@/lib/actions/ruleFollows";
import { RULE_PAGE_SIZE, type ListRule } from "@/lib/data/ruleFollows";
import { stageLabel } from "@/lib/data/rulesKinds";
import { followHref } from "@/lib/follow/kinds";
import { formatDate, sharedZone } from "@/lib/format";

export function ListRules({
  slug,
  listId,
  rows,
  suggested,
  owners,
  canEdit,
  reads,
}: {
  slug: string;
  listId: string;
  rows: ListRule[];
  suggested: { target: string; label: string; bills: string }[];
  owners: { value: string; label: string }[];
  canEdit: boolean;
  reads: { adapter: string; asOf: Date | null }[];
}) {
  if (rows.length === 0 && suggested.length === 0) return null;
  return (
    <section className="section" aria-labelledby="list-rules">
      <div className="section-head">
        <h2 id="list-rules">Rulemakings</h2>
        {/* The reads cover every rules source, so no one jurisdiction's zone fits. */}
        <SourceLine sources={reads} timeZone={sharedZone([])} />
      </div>
      {rows.length === RULE_PAGE_SIZE ? <p className="note">Showing the first {RULE_PAGE_SIZE} rulemakings.</p> : null}
      {rows.length > 0 ? (
        <ul className="row-list">
          {rows.map((r) => (
            <li key={r.id}>
              <div className="row-list-main">
                <Link className="tap" href={r.path}>
                  {r.label}
                </Link>
                <p className="note">
                  {r.stage ? `${stageLabel(r.stage)}.` : ""}
                  {r.nextOn ? ` Next date ${formatDate(r.nextOn)}.` : ""}
                </p>
              </div>
              <Link className="tap" href={followHref("rulemaking", r.target)}>
                Alert
              </Link>
              {canEdit ? (
                <>
                  <form action={updateListRuleAction.bind(null, slug, listId, r.id)} className="rule-fields">
                    <div className="rule-field">
                      <span aria-hidden="true">Owner</span>
                      <MenuSelect
                        name="assignee"
                        label="Owner"
                        defaultValue={r.assigneeId ?? ""}
                        options={[{ value: "", label: "Unassigned" }, ...owners]}
                      />
                    </div>
                    <div className="rule-field">
                      <span aria-hidden="true">Position</span>
                      <MenuSelect
                        name="position"
                        label="Position"
                        defaultValue={r.position}
                        options={GRADES.map((g) => ({ value: g, label: GRADE_LABELS[g] }))}
                      />
                    </div>
                    <label className="rule-field">
                      <span>Note</span>
                      <input type="text" name="note" defaultValue={r.note ?? ""} maxLength={2000} />
                    </label>
                    <button type="submit" className="btn">
                      Save
                    </button>
                  </form>
                  <form action={removeListRuleAction.bind(null, slug, listId, r.id)} className="mt-2">
                    <ConfirmButton action="Remove" thing="this rulemaking" className="btn" detail="Its position and note on this list are deleted." />
                  </form>
                </>
              ) : (
                <span className="block note">
                  {[GRADE_LABELS[r.position], owners.find((o) => o.value === r.assigneeId)?.label, r.note]
                    .filter(Boolean)
                    .join(". ")}
                </span>
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {suggested.length > 0 ? (
        <>
          <h3>Rules that follow from these bills</h3>
          <ul className="row-list">
            {suggested.map((s) => (
              <li key={s.target}>
                <form action={addListRuleAction.bind(null, slug)}>
                  <input type="hidden" name="kind" value="rulemaking" />
                  <input type="hidden" name="target" value={s.target} />
                  <input type="hidden" name="listId" value={listId} />
                  <input type="hidden" name="from" value="list" />
                  {s.label} <span className="note">Names {s.bills}. </span>
                  <button type="submit" className="btn">
                    Add to list
                  </button>
                </form>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  );
}
