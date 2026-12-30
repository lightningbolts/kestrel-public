"use client";
import { useCallback, useEffect, useState } from "react";
import { fullViewHref } from "@/lib/assistant/client/view";
import { Drawer } from "./Drawer";
import { useAssistantStore } from "./AssistantProvider";
import type { PageSubject } from "@/lib/assistant/client/suggestion";
export function FullView({ user, chatId, context }: { user: string; chatId?: string; context?: { page: string; subject: PageSubject | null } }) {
  const store = useAssistantStore();
  // Swap the address in place: a router navigation would re-render the server page and remount the
  // whole chat view, which blanked it for a moment on every chat switch.
  const changeChat = useCallback((id: string) => {
    const href = fullViewHref(id, context);
    if (window.location.pathname + window.location.search !== href) window.history.replaceState(window.history.state, "", href);
  }, [context]);
  const [ready, setReady] = useState(false);
  useEffect(() => { store.hydrate(window.sessionStorage, user); setReady(true); }, [store, user]);
  return ready ? <Drawer onChatChange={changeChat} id="assistant-page" fullPage settled initialThreadId={chatId} context={context} onClose={() => {}} /> : <main className="ask-full" aria-busy="true" />;
}
