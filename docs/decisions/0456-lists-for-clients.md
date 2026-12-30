# 0456 Editors make a list for a client from "New list"

Date: 2026-12-02

## Context

A client's bills come from the client's lists (`app.watchlists.client_id`; technical spec section 6; decisions 0143 and 0147), and a client's empty folder tells editors to "Add bills to one of the client's lists." But no form set a list's client: the folder tree's "New list" sent only a name, and `createListAction` read a `clientId` that nothing sent. In production on 2026-12-02 a firm workspace added two clients and had no way to give either one a bill, so client folders, client positions, guests' lists, client reports, and client conflicts stayed empty (K-387).

## Decision

1. **"List for" on "New list".** When the workspace has current clients, the form shows a "List for" menu (the shared `MenuSelect`, so it works without scripts): the workspace first, labeled as the position editor labels it ("<workspace> (the workspace)", now one helper, `workspaceHolder`), then each current client by name. The default is the workspace. A workspace with no current clients sees the form as before. This follows the same data as the Clients group: a firm workspace with no clients yet has nothing to choose.
2. **From the client's folder.** When a client's folder is empty, editors also get the form there, with "List for" set to that client. The empty-state sentence is unchanged. An archived client's folder gets no form.
3. **The server checks the client.** `createListAction` accepts a client id only when it is a well-formed id of a current (not archived) client in this workspace, looked up by `workspace_id` in code (`currentClientId`), not left to row-level security (AGENTS.md rule 16). Anything else returns to the workspace with `?error=Choose a client from the list` and inserts nothing. Viewers and client guests are refused as before, and the plan's list limit still applies after the client check.
4. **No migration.** `app.watchlists.client_id` already exists.

## Consequence

- A firm can now give a client bills, and everything keyed on a client's lists starts to fill.
- A list's client is set only when it is made. Moving an existing list to another client is not offered; that would be a separate task.
- The refusal returns to the workspace home, as the other "New list" refusals do, even when the form was sent from a client's folder.
