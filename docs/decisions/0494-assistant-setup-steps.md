# 0494 Step-by-step setup for each AI assistant on the Account page

- Date: 2026-12-03
- Task: K-436. Builds on decisions 0157 (K-160, connected assistants) and 0411 (K-339, the Account page).

## Context

The owner said on 2026-12-03 that the steps to connect an AI assistant to Kestrel's MCP server
should be much clearer. The "Connected assistants" section was one paragraph: add a connector in
Claude or ChatGPT with the address, sign in, revoke to disconnect. It named no menu and said
nothing about Claude Code or Cursor. Neon wrote the new copy, applied as written.

## Decision

- `app/account/AssistantSetup.tsx` renders, under the existing heading: the intro, the address in
  a code box with a Copy button, a segmented control of four clients (Claude, ChatGPT, Claude Code,
  Cursor and other MCP clients) over each client's numbered steps, and "What you can ask". The
  revoke sentence sits between the steps and the table.
- The control is the segmented control's button form (`.seg` with `aria-pressed` and `SegThumb`,
  as `BillOpenSwitch`), not `Tabs`: the design spec's tabs carry a count and a query parameter,
  and these are 2 to 5 views of the same thing. The choice is not kept in the address.
- Copy uses the `btn` button and the words the drafting screen already uses: "Copy", then
  "Copied" for 2.2 s. A refused clipboard leaves the button at "Copy"; the code stays selectable.
- The Claude Code command and the Cursor entry are copyable code blocks. The Cursor block is the
  whole `mcp.json` (`{ "mcpServers": { "kestrel": { "url": ... } } }`, pretty-printed) in place
  of the bare entry line, so it can be pasted into an empty file.
- Every section is in the server's HTML. Only CSS under `@media (scripting: enabled)` shows the
  control and the Copy buttons and hides the unchosen sections, so the page does not move on load,
  and with scripts off all four sections show in order, each under its own heading (visually hidden
  when scripts run, since the control names the section). Copy buttons are hidden without scripts
  because they cannot work; the address stays selectable.
- Below 480 px the control takes two rows of two, and code boxes wrap long lines, so the section
  fits a 375 px screen.
- The empty state is one sentence, "No AI assistants are connected yet.", since the steps are
  above it. The revoke toast is "Assistant disconnected. Access stops within a minute."

## Consequence

The MCP server, OAuth, and `lib/actions/assistants.ts` are unchanged. When a client renames its
menus, only the copy in `setupClients` changes. `test/k436-assistant-setup.test.tsx` pins the copy,
the order, the address in each place, and the scripts-off and phone rules.
