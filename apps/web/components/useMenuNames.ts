"use client";
// The workspace and list names of a public page's Track or Follow menu (K-919, decision 0820). The
// page's HTML carries none, so a shared screen, a saved copy, or a return from sign-in shows none.
// They are read as the signed-in reader when that reader opens the menu, and only then.
import { useRef, useState } from "react";
import { menuNamesAction } from "@/lib/actions/track";
import type { MenuNames } from "@/lib/data/track";

export function useMenuNames(back: string): { names: MenuNames | null; failed: boolean; load: () => void } {
  const [names, setNames] = useState<MenuNames | null>(null);
  const [failed, setFailed] = useState(false);
  // A press while the names are on their way (K-1228 reads them ahead) waits for that read.
  const reading = useRef(false);
  const load = () => {
    if (reading.current) return;
    reading.current = true;
    setFailed(false);
    menuNamesAction(back)
      .then(setNames, () => setFailed(true))
      .finally(() => (reading.current = false));
  };
  return { names, failed, load };
}
