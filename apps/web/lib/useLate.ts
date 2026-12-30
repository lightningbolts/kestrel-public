"use client";
// A value the server is still reading when the frame around it is already on screen (K-1238, decision
// 1005). The server passes the promise; the part draws nothing until it ends. A loading boundary would
// drop the value in with no motion, and would hide it again on a refresh: here the value on screen
// stays until the next one is read, also when that read fails (null).
import { useEffect, useState } from "react";

export type Late<T> = T | Promise<T | null>;

const isPromise = <T,>(value: Late<T>): value is Promise<T | null> => typeof (value as { then?: unknown } | null)?.then === "function";

/** The value, or undefined until it has been read once. */
export function useLate<T>(value: Late<T>): T | undefined {
  const [read, setRead] = useState<{ value: T }>();
  useEffect(() => {
    if (!isPromise(value)) return;
    let on = true;
    const settle = (next: T | null) => {
      if (on && next !== null) setRead({ value: next });
    };
    value.then(settle, () => undefined);
    return () => {
      on = false;
    };
  }, [value]);
  return isPromise(value) ? read?.value : value;
}
