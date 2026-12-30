# 0878 A page changes the rules only when it proves what it is

## Context

The rules loaders were checked before their cron lines were turned on. A broken site can answer with status 200 and an empty folder, another folder, another section, or fewer documents than it counts. The loaders believed some of those answers:

- An empty title listing removed the chapters of a WAC title with three or fewer, and an empty listing on a first load still counted as a complete walk.
- A WAC section file was stored under the section asked for, whatever number it printed.
- An empty register listing marked the whole year as read, so its filings would alert when they were found later.
- Federal Register dates that failed in a backfill were read again by the next scheduled run with alerts on.
- The Federal Register's document count was never compared with the documents received.

The pages stored on 2026-12-23 also showed that the WAC lists group headings as if they were sections (`WAC 110-145-183499`, "MEDICAL SAFETY"). The loader already left out the numbers that end in 999, but 73 of the 139 other short or six-digit files read are headings too. Each one failed as a section, so its chapter and title never finished.

## Decision

An answer that does not prove it is the whole page asked for writes nothing, is logged as an error, and is read again.

- **Listings:** the heading must name the folder asked for. The WAC root always lists a title, and a title folder is never empty. A chapter folder may be empty only when we hold no such chapter, because the source keeps the folders of old chapters.
- **WAC sections:** the file must be whole (it ends with `</html>`), and every number it prints must be exactly the section's.
- **Group headings:** a file is skipped, and counted in `group_headings_skipped`, only when it has the source's centered-heading layout and no section marks, is not in the chapter's own table, and is not stored. It is read again on each walk (one or two hundred small files), so a real section is never left out for good.
- **Register:** a year not yet read in full needs an issue, and an issue already published needs filings of its own, not only reprints. Folders made ahead of time may be empty.
- **Federal Register:** the documents must be inside the dates asked for and as many as the last page's count says. An empty answer never settles dates that were saved to be read again, unless they are a weekend. More than a week with no document is refused.
- **Alerts:** dates a backfill could not read are kept as `pending_history` in the cursor, and are read later without events. Dates a live run could not read stay in `pending_windows` and still alert; a backfill skips the documents of those dates and leaves them to the live run.

The checks were run on pages stored in production. All 1,723 listings name their folder. Of 2,781 section files, every one ends with `</html>`, the 2,708 sections print exactly their own number, and the other 73 all have the centered-heading layout.

Two answers are still believed:

- A complete title listing that no longer lists up to three chapters (or a quarter) removes them, because that is what a repeal looks like.
- A filing published in the last seven days that a backfill could not read may alert when a live run reads it, because it is new to our users.

## Consequence

- No migration, and one small extra request for each group heading on a WAC walk.
- WAC titles with group headings finish on the next `wac --backfill`.
- A Federal Register backfill that is killed saves nothing about the dates it had not reached. Run it again: stored documents are not fetched twice.
- A scheduled Federal Register run reads seven days. After an outage longer than that, run `fr --since` for the missing dates.
