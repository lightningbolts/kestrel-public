// The bill-type group a dashboard counts (K-453, decision 0509), as a themed select in a GET form
// that submits on a choice, laid out as LegislatureSwitch is. With scripts off, MenuSelect's native
// select picks the group and the form's button submits it (decision 0067).
import Form from "next/form";
import { MenuSelect } from "./MenuSelect";
import { BILL_TYPE_LABEL, type BillTypeGroup } from "@/lib/map/billTypes";

export function BillTypeSwitch({
  action,
  current,
  options,
  keep = {},
}: {
  /** The page the form reloads, such as "/dashboards/wa". */
  action: string;
  current: BillTypeGroup;
  options: { value: BillTypeGroup; label: string }[];
  /** Other query values the page keeps, sent as hidden fields. */
  keep?: Record<string, string>;
}) {
  return (
    <Form action={action} scroll={false} data-keep-scroll="" className="menu-form" data-bill-type-switch="">
      <span className="label-inline">{BILL_TYPE_LABEL}</span>
      {Object.entries(keep).map(([k, v]) => (
        <input key={k} type="hidden" name={k} value={v} />
      ))}
      <MenuSelect name="type" label={BILL_TYPE_LABEL} defaultValue={current} submitOnChange options={options} />
      <noscript>
        <button className="btn" type="submit">
          Show
        </button>
      </noscript>
    </Form>
  );
}
