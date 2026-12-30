# 0784 Global search everywhere

## Context

Readers need to find a code or a workspace item from the same dialog as a bill. Code trees can contain thousands of headings and small map blocks cannot fit their names.

## Decision

Search live statute nodes with partial indexes for citation prefixes, citation numbers and heading words. Share those reads with the law pages. Open code roots in Outline and keep each explicit view available.

Use the workspace in the current URL, then the last workspace cookie, with the law explorer’s membership fallback. Run private reads separately through the workspace transaction helper. Keep saved chats on the existing personal search path. Never cache a combined response.

## Consequence

The loader maintains three more indexes. Readers can switch workspaces to change the scope of private results. Public law searches use only public records.
