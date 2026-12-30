# 0815 Page client conflicts in PostgreSQL

Date: 2026-12-21

Task: K-914.

## Context

Decision 0158 specified 50 conflicts per page. The Worker built every flag before slicing that list, including when checking one acknowledgment.

## Decision

Use the workspace table size of 100 for the conflicts page. PostgreSQL ranks reasons and returns the requested page and counts in one statement. Break ties after the bill identifier and both client names with the existing acknowledgment key. Keep the last page when the requested page is past the end.

## Consequence

The Worker receives at most 100 flags per page. Existing acknowledgment keys and visibility rules still apply. The bill and client views keep their filtered lists.
