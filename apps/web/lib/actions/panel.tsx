"use server";
// The side panel's content (decision 0042). The panel calls this server function with the path of
// the page it shows, and gets back that page's head and first rows as rendered React. It reads the
// same data the full page reads: the public pages' shared reads (lib/data/pageLoads.ts), and for
// a workspace bill the same billPage read, as the signed-in user inside their workspace. The
// public reads stay in the shared cache because nothing in them depends on the reader; the
// workspace read never touches it.
//
// Middleware gates the request like any other to the page it is called from: a session and the
// workspace limit on a workspace page, the public limit on a public one. The workspace branch
// checks the session itself as well, so a call from a public page cannot read a workspace.
import { currentUserId } from "@/lib/auth";
import { inWorkspace, NotFound } from "@/lib/db";
import { billPage } from "@/lib/data/billPage";
import { loadBill, loadCommittee, loadPerson, loadPersonSurvivor, loadPersonVotes } from "@/lib/data/pageLoads";
import { matchPanel } from "@/lib/panel";
import {
  billPanel,
  committeePanel,
  personPanel,
  workspaceBillPanel,
  type PanelContent,
} from "@/components/PanelViews";

/** The panel for `path`, or null when there is no such record or this reader may not see it. */
export async function loadPanel(path: string): Promise<PanelContent | null> {
  const match = typeof path === "string" ? matchPanel(path) : null;
  if (!match) return null;
  const [a = "", b = "", c = ""] = match.params;
  switch (match.kind) {
    case "person": {
      const withVotes = async (id: string) => {
        const data = await loadPerson(id, null);
        return data ? { ...data, ...(await loadPersonVotes(id, data.m.jurisdictionId)) } : null;
      };
      const data = await withVotes(a.toLowerCase());
      if (data) return personPanel(a, data);
      // A merged profile a workspace still follows shows the survivor, as its page redirects (decision 0107).
      const survivor = await loadPersonSurvivor(a);
      const kept = survivor ? await withVotes(survivor) : null;
      return kept && survivor ? personPanel(survivor, kept) : null;
    }
    case "committee": {
      const data = await loadCommittee(a.toLowerCase());
      return data ? committeePanel(data) : null;
    }
    case "bill": {
      const data = await loadBill(a, b, c);
      return data ? billPanel(path, data) : null;
    }
    case "workspaceBill": {
      const userId = await currentUserId();
      if (!userId) return null;
      try {
        const data = await inWorkspace(userId, a, (tx) => billPage(tx, b.toLowerCase()), { readOnly: true });
        return data ? workspaceBillPanel(path, data) : null;
      } catch (error) {
        if (error instanceof NotFound) return null;
        throw error;
      }
    }
  }
}
