"use client";

// The dashboards index's tables (K-415, decision 0473) as a client component. The page passes the
// same row objects it passes to the map, and React sends an object it has already sent as a
// reference, so each legislature's figures reach the browser once: in the map's props, with the
// table's HTML rendered from them on the server. As server components the two tables went out a
// second time in the RSC payload, beside the map's copy.
import type { ComponentProps } from "react";
import { LegislatureTable as Table } from "./NationalMap";

export function LegislatureTable(props: ComponentProps<typeof Table>) {
  return <Table {...props} />;
}
