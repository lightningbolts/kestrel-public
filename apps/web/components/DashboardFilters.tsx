// The workspace Dashboard's client and legislature filters, and the line that says what they show.
// The filters have a row of their own right under the title, from the left: nothing a choice rewrites
// sits above or beside them, so pressing one never moves it (design spec section 10, K-1075).
import Form from "next/form";
import { MenuSelect } from "./MenuSelect";
import { Segmented } from "./Segmented";
import { DEFAULT_TIME_ZONE, formatDateTime, plural } from "@/lib/format";

const Show = () => (
  <noscript>
    <button type="submit" className="btn">
      Show
    </button>
  </noscript>
);

export function DashboardFilters({
  action,
  clients,
  client,
  clientHref,
  legislatures,
  legislature,
  billCount,
  updatedAt,
}: {
  action: string;
  clients: readonly { id: string; name: string }[];
  client: string | null;
  clientHref: (id: string | null) => string;
  /** The legislatures the chosen client's bills are in. */
  legislatures: readonly { abbr: string; name: string }[];
  legislature: string | null;
  billCount: number;
  updatedAt: Date | string | null;
}) {
  const shown = [clients.find((c) => c.id === client)?.name, legislatures.find((l) => l.abbr === legislature)?.name].filter(Boolean);
  return (
    <>
      {clients.length > 0 || legislatures.length > 0 ? (
        <div className="actions dash-filters">
          {/* More than two clients are a menu: long names side by side were crushed on a phone (K-1063). */}
          {clients.length > 2 ? (
            <Form action={action} scroll={false} data-keep-scroll="" className="row menu-form" data-client-filter="">
              {legislature ? <input type="hidden" name="j" value={legislature} /> : null}
              <MenuSelect
                name="client"
                label="Client"
                defaultValue={client ?? ""}
                submitOnChange
                options={[{ value: "", label: "All clients" }, ...clients.map((c) => ({ value: c.id, label: c.name }))]}
              />
              <Show />
            </Form>
          ) : clients.length > 0 ? (
            <div className="view-switch" data-client-filter="">
              <Segmented
                label="Client"
                current={client ?? ""}
                options={[
                  { value: "", label: "All clients", href: clientHref(null) },
                  ...clients.map((c) => ({ value: c.id, label: c.name, href: clientHref(c.id) })),
                ]}
              />
            </div>
          ) : null}
          {/* A national workspace narrows every panel to one legislature (decision 0315). It stays when a
              client's bills sit in one legislature. */}
          {legislatures.length > 0 ? (
            <Form action={action} scroll={false} data-keep-scroll="" className="row menu-form" data-legislature-filter="">
              {client ? <input type="hidden" name="client" value={client} /> : null}
              <MenuSelect
                name="j"
                label="Legislature"
                defaultValue={legislature ?? ""}
                submitOnChange
                options={[
                  { value: "", label: `All legislatures (${legislatures.length})` },
                  ...legislatures.map((l) => ({ value: l.abbr, label: l.name })),
                ]}
              />
              <Show />
            </Form>
          ) : null}
        </div>
      ) : null}
      <div className="meta">
        {shown.length > 0 ? `${shown.join(", ")}: ` : null}
        {plural(billCount, "tracked bill")}. {updatedAt ? `Updated ${formatDateTime(updatedAt, DEFAULT_TIME_ZONE)}. ` : null}
        Counts refresh every 10 minutes.
      </div>
    </>
  );
}
