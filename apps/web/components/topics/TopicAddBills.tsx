"use client";
// The state panel's "add bills to a list" form (K-951): the row checkboxes sit in the bills table
// with this form's id, so they submit with it. The button names how many are ticked; with scripts
// off it still posts the ticked bills and the chosen list.
import { useEffect, useState } from "react";
import { ActionForm, type FormAction } from "@/components/ActionForm";
import { MenuSelect } from "@/components/MenuSelect";
import { SubmitButton } from "@/components/SubmitButton";
import { COPY, fill } from "@/lib/topics/copy";

export function TopicAddBills({
  action,
  formId,
  lists,
  rowCount,
}: {
  action: FormAction;
  formId: string;
  lists: { id: string; name: string }[];
  /** The bills on this page; at most 25 can be ticked. */
  rowCount: number;
}) {
  const [count, setCount] = useState(0);
  useEffect(() => {
    const inputs = () =>
      [...document.querySelectorAll<HTMLInputElement>('input[type="checkbox"][form]')].filter(
        (el) => el.getAttribute("form") === formId,
      );
    const update = () => setCount(Math.min(rowCount, inputs().filter((el) => el.checked).length));
    update();
    document.addEventListener("change", update);
    return () => document.removeEventListener("change", update);
  }, [formId, rowCount]);
  if (lists.length === 0) return null;
  return (
    <ActionForm action={action} id={formId} className="row topic-add-form">
      <div className="field">
        <label>List</label>
        <MenuSelect
          name="listId"
          label="List"
          defaultValue={lists[0]!.id}
          options={lists.map((l) => ({ value: l.id, label: l.name }))}
        />
      </div>
      <SubmitButton className="btn">{fill(COPY.ws_add, { count: String(count) })}</SubmitButton>
    </ActionForm>
  );
}
