"use client";
// The map's Bill type menu (K-453, decision 0509). The bill figures for each group are separate
// precomputed rows, so a choice asks the server for the page again with the new `type` in the
// address (the map, its legend, and the tables under it then count the same group); the map keeps
// its place. Until the page hydrates the menu is MenuSelect's native select; a choice made there is
// applied once the page hydrates, through the router (K-645, lib/toggleGuard.ts). It records the
// switch so a full load keeps the reader's place (K-646, lib/keepScroll.ts).
import { useContext } from "react";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { MenuSelect } from "@/components/MenuSelect";
import { BILL_TYPE_LABEL, type BillTypeGroup } from "@/lib/map/billTypes";
import { keepScrollTo } from "@/lib/keepScroll";

type Props = {
  current: BillTypeGroup;
  options: { value: BillTypeGroup; label: string }[];
  /** Called with the group picked, before the page is asked for again. */
  onPick: (type: BillTypeGroup) => void;
};

/** The current address with `type` set, or dropped for "All". */
export function withBillType(href: string, type: BillTypeGroup): string {
  const url = new URL(href, "https://k.invalid");
  if (type === "all") url.searchParams.delete("type");
  else url.searchParams.set("type", type);
  const q = url.searchParams.toString();
  return `${url.pathname}${q ? `?${q}` : ""}${url.hash}`;
}

export function BillTypeMenu({ current, options, onPick }: Props) {
  // The router from context, not useRouter, so the menu also renders where no router is mounted.
  const router = useContext(AppRouterContext);
  return (
    <MenuSelect
      name="type"
      label={BILL_TYPE_LABEL}
      options={options}
      defaultValue={current}
      onChange={(v) => {
        const type = v as BillTypeGroup;
        onPick(type);
        const to = withBillType(window.location.pathname + window.location.search, type);
        // It is neither a link nor a form, so it records the switch for a full load itself (K-646).
        keepScrollTo(to);
        router?.replace(to, { scroll: false });
      }}
    />
  );
}
