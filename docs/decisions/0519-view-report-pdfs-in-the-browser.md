# 0519 View report PDFs in the browser

- Date: 2026-12-04
- Task: K-466

## Context

The owner asked to make report PDFs viewable without downloading them. Every saved report's file linked to `/w/[ws]/reports/runs/[id]/file` (K-16, decision 0021), which always answers `Content-Disposition: attachment`, so a click saved the file. The reports page is the one place report files are listed, for members and for a client's guests alike; the amendment draft page lists its Word exports through the same `RunList`.

## Decision

1. **A viewer page for each PDF.** `/w/[ws]/reports/runs/[id]` shows the report's name as the title, when the file was made, a Download button, an Open in a new tab button, and the PDF full width in a frame, with the workspace's own Back link. The browser's own PDF viewer draws it, so the request only streams the stored file: nothing is rendered or parsed in a Workers request (AGENTS.md rule 24). The page answers 404 for any run that is not a finished PDF the member may read.
2. **An inline route beside the download route.** `/w/[ws]/reports/runs/[id]/inline` serves the same file through `serveRunFile` with `Content-Disposition: inline`. It answers inline only for a PDF; a Word or CSV file still downloads from either route. Both routes now send `X-Frame-Options: SAMEORIGIN` and `Content-Security-Policy: frame-ancestors 'self'`, so only Kestrel's own pages can frame a client's file. `/file` still downloads, so the separate Download action keeps working.
3. **Phones open the file in its own tab.** iOS Safari draws only the first page of a PDF inside a frame. On a screen narrower than 768 px or with a coarse pointer, the frame is hidden and the page offers Open the PDF, which opens the inline route in its own tab, where the browser pages through the whole file. This is CSS only (`app/styles/controls.css`); rendering the pages to images would cost worker or request CPU for no gain over the system viewer.
4. **Word stays download-only.** A browser has no built-in viewer for a Word file. The only ready-made viewers are Google's and Microsoft's, which fetch the file from their servers, and that would hand a client's report to a third party. Converting to HTML ourselves would be new worker work for a format whose PDF twin is one click away. So Word and CSV files keep a single link that downloads.
5. **Same access rules.** The page reads the run through `loadWorkspace` and `runFile`, so it needs a session, workspace membership through `apps/web/lib/db`, and, for a client's guest, a report shared with that guest's client; the routes call `serveRunFile`, which checks the same. Middleware's session and rate limit apply to all three, and the auth sweep finds the new page and route on its own.
6. **The list's skeleton moves into a route group.** The Reports page's `loading.tsx` wrapped every page under it, so the viewer's not found streamed as HTTP 200. The list page, its skeleton and `ClientShareFields` move to `reports/(index)/`, as the drafts pages do, and the URL stays `/w/[ws]/reports`. The viewer has its own skeleton entry and no loading file, so a run it may not show answers 404.

## Consequence

- In the list of saved reports a PDF's line ("PDF file, Dec 2, 2026, 1:58 PM PST") opens the viewer and a Download link sits beside it; a Word file's line downloads as before.
- The PDF frame's title bar shows the document's own title where the renderer sets one; Chrome falls back to the address's last part, "inline", for a PDF without a title.
