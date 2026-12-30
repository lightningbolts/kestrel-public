"use client";
// A list that the server renders and later changes (K-1051, decision 0919): a row the page did not
// load with grows in, and a row that is gone folds away before it leaves, each on `Grow`'s motion
// (components/Unfold.tsx). The first row grows the list as the empty note folds, and the last one
// does the reverse. New rows from the server part way through never cut a motion short: a row on its
// way out stays, just after the row it followed, until its own fold ends.
//
// A removal inside a row (ActionForm's `remove`) folds the row as it is sent, through `RowLeave`,
// and grows it back if the server refuses.
import { createContext, useCallback, useEffect, useMemo, useOptimistic, useRef, useState, type ReactNode } from "react";
import { Grow } from "./Unfold";

export type GrowRow = { key: string; node: ReactNode };

/** Folds the row around a form away while its action runs; null outside a GrowList. */
export const RowLeave = createContext<(() => void) | null>(null);

/** The new rows, with each row that left kept just after the row it followed. */
export function withLeaving(held: GrowRow[], rows: GrowRow[]): GrowRow[] {
  const out = [...rows];
  held.forEach((row, i) => {
    if (out.some((x) => x.key === row.key)) return;
    const before = held.slice(0, i).reverse().find((x) => out.some((y) => y.key === x.key));
    out.splice(before ? out.findIndex((y) => y.key === before.key) + 1 : 0, 0, row);
  });
  return out;
}

function Leaving({ set, id, children }: { set: (key: string) => void; id: string; children: ReactNode }) {
  const leave = useCallback(() => set(id), [set, id]);
  return <RowLeave.Provider value={leave}>{children}</RowLeave.Provider>;
}

export function GrowList({
  rows,
  className,
  rowClassName,
  empty,
  emptyClassName,
}: {
  rows: GrowRow[];
  className?: string;
  rowClassName?: string;
  /** What takes the list's place when it has no rows. */
  empty?: ReactNode;
  emptyClassName?: string;
}) {
  const [seen, setSeen] = useState(rows);
  const [held, setHeld] = useState(rows);
  // Rows whose removal is on its way to the server. React takes them back when the action ends, so a
  // refused removal grows the row back.
  const [sent, send] = useOptimistic<string[], string>([], (keys, key) => [...keys, key]);
  // Rows that folded away before the server's answer came: they leave with it.
  const folded = useRef(new Set<string>());
  const inRows = (key: string) => rows.some((r) => r.key === key);
  if (seen !== rows) {
    setSeen(rows);
    setHeld(withLeaving(held.filter((r) => inRows(r.key) || !folded.current.has(r.key)), rows));
  }
  // What the page loaded with stays still; what comes later grows in.
  const [ready, setReady] = useState(false);
  useEffect(() => setReady(true), []);
  const here = useMemo(() => new Set(rows.map((r) => r.key).filter((k) => !sent.includes(k))), [rows, sent]);
  useEffect(() => here.forEach((k) => folded.current.delete(k)), [here]);
  const drop = (keys: string[]) => {
    for (const k of keys) if (inRows(k)) folded.current.add(k);
    setHeld((h) => h.filter((r) => !keys.includes(r.key) || inRows(r.key)));
  };
  return (
    <>
      {empty ? (
        <Grow show={here.size === 0} appear={ready} className={emptyClassName}>
          {empty}
        </Grow>
      ) : null}
      <Grow as="ul" show={here.size > 0} appear={ready} keep={rows.length > 0} onGone={() => drop(held.map((r) => r.key))} className={className}>
        {held.map((r) => (
          <Grow
            as="li"
            key={r.key}
            show={here.has(r.key)}
            appear={ready}
            // Its form still waits for the server, and shows why if it is refused.
            keep={inRows(r.key)}
            onGone={() => drop([r.key])}
            className={rowClassName}
          >
            <Leaving set={send} id={r.key}>
              {r.node}
            </Leaving>
          </Grow>
        ))}
      </Grow>
    </>
  );
}

/** One part that comes and goes with its content: what it last held stays while it folds away. */
export function GrowWhen({ children, className, as, ...rest }: { children: ReactNode; className?: string; as?: "div" | "p" } & { [data: `data-${string}`]: string | undefined }) {
  const has = children !== null && children !== undefined && children !== false;
  const [last, setLast] = useState(children);
  if (has && last !== children) setLast(children);
  return (
    <Grow as={as} show={has} className={className} {...rest}>
      {has ? children : last}
    </Grow>
  );
}
