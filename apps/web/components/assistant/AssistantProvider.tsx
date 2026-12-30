"use client";
import { createContext, useContext, useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { AssistantStore } from "@/lib/assistant/client/store";

/** Where the map tiles are, for a map drawn in the chat; null draws its table instead. */
const TilesContext = createContext<string | null>(null);
export const useTilesUrl = () => useContext(TilesContext);

const Context = createContext<AssistantStore | null>(null);
// Standalone component tests and isolated previews can supply their own provider.
export function AssistantProvider({ children, tilesUrl = null }: { children: ReactNode; tilesUrl?: string | null }) {
  const [store] = useState(() => new AssistantStore());
  return <Context.Provider value={store}><RecoveryRunner /><TilesContext.Provider value={tilesUrl}>{children}</TilesContext.Provider></Context.Provider>;
}
export function useAssistantStore() {
  const provided = useContext(Context);
  const [standalone] = useState(() => new AssistantStore());
  const store = provided ?? standalone;
  useSyncExternalStore(store.subscribe, store.snapshot, store.serverSnapshot);
  return store;
}

function RecoveryRunner() {
  const store = useAssistantStore();
  const pending = store.all().filter((chat) => chat.restoring).map((chat) => chat.id).join(",");
  useEffect(() => {
    const leaving = () => store.suspendPersistence();
    const returning = (event: PageTransitionEvent) => { if (event.persisted) store.resumePersistence(); };
    window.addEventListener("pageshow", returning);
    window.addEventListener("pagehide", leaving);
    return () => { window.removeEventListener("pagehide", leaving); window.removeEventListener("pageshow", returning); };
  }, [store]);
  useEffect(() => {
    if (!pending) return;
    let mounted = true;
    void import("@/lib/assistant/client/run").then(({ resumeSavedTurn }) => {
      if (!mounted) return;
      for (const id of pending.split(",")) if (store.get(id)?.restoring) resumeSavedTurn(store, id);
    }).catch(() => {
      if (!mounted) return;
      for (const id of pending.split(",")) {
        const chat = store.get(id);
        if (chat?.restoring) store.patch(id, { restoring: false, turns: chat.turns.map((turn) => turn.running ? {
          ...turn, running: false, resumeError: "Could not load the assistant. Check your connection and retry.",
        } : turn) });
      }
    });
    return () => { mounted = false; };
  }, [pending, store]);
  return null;
}
