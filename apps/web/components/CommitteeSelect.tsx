// The "Highlight committee" picker in the seat chart's GET forms (K-40), and the people
// directory's committee filter (K-50), which names each committee's chamber and submits on a
// choice. With JavaScript off, MenuSelect's native select picks the committee and the form's
// button submits it (decision 0067).
import { MenuSelect } from "./MenuSelect";

export function CommitteeSelect({
  name = "committee",
  picked,
  committees,
  label = "Highlight committee",
  noneLabel = "None",
  submitOnChange,
  onChange,
}: {
  /** The query key the menu sends; the people page's chart sends `hl` for a legislature the list leaves out. */
  name?: string;
  picked: string | null;
  /** `help` is a second line under the name, such as the committee's chamber. */
  committees: { id: string; name: string; help?: string | null }[];
  label?: string;
  noneLabel?: string;
  submitOnChange?: boolean;
  /** Called with the chosen id ("" for none), for a picker that redraws in place (K-326). */
  onChange?: (value: string) => void;
}) {
  return (
    <>
      <span className="label-inline">{label}</span>
      <MenuSelect
        name={name}
        label={label}
        defaultValue={picked ?? ""}
        submitOnChange={submitOnChange}
        onChange={onChange}
        options={[
          { value: "", label: noneLabel },
          ...committees.map((c) => ({ value: c.id, label: c.name, ...(c.help ? { help: c.help } : {}) })),
        ]}
      />
    </>
  );
}
