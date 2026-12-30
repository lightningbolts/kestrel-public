// The legislature a page shows, as a themed select (design spec section 4) in a GET form that
// submits on a choice. With scripts off, MenuSelect's native select picks the legislature and the
// form's button submits it (decision 0067). Congress is called Congress (design spec section 9).
import Form from "next/form";
import { MenuSelect } from "./MenuSelect";

export function LegislatureSwitch({
  action,
  current,
  legislatures,
  hidden,
}: {
  /** The page the form reloads, such as "/hearings". */
  action: string;
  current: string;
  legislatures: { abbr: string; label: string }[];
  /** Other query values the switch keeps, such as the hearings page's filters (K-450). */
  hidden?: Record<string, string | undefined>;
}) {
  return (
    <Form action={action} scroll={false} data-keep-scroll="" className="menu-form" data-legislature-switch="">
      <span className="label-inline">Legislature</span>
      {Object.entries(hidden ?? {}).map(([k, v]) => (v ? <input key={k} type="hidden" name={k} value={v} /> : null))}
      <MenuSelect
        name="state"
        label="Legislature"
        defaultValue={current}
        submitOnChange
        options={legislatures.map((l) => ({ value: l.abbr, label: l.label }))}
      />
      <noscript>
        <button className="btn" type="submit">
          Show
        </button>
      </noscript>
    </Form>
  );
}
