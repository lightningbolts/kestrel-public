# 0983: North Carolina's sweep reads a bill's page first

- **Date:** 2026-12-28
- **Task:** K-1213. Changes decision 0358 for the sweep only.

## Context

North Carolina's sweep reads each of its 2,343 bills about once a day, two requests each: the history
feed and the bill page. It is there for what the action feeds do not show, and almost every read finds
nothing. The history feed carries the time it was built, so no two copies are the same and each was
stored again; the page was stored again too, though its bytes repeat exactly.

A replay of every stored pair of reads from November 29 to December 28, 2026 (61,065 reads of 2,343
bills) found:

- the parsed history never differed between the first and last read of a stretch in which the page did
  not change;
- all 36 changes of a history came with a change of the page.

## Decision

1. The sweep asks for the page first. If its SHA-256 is that of the bill's last committed read, the bill
   is done: no history request, nothing stored again.
2. Otherwise the bill is read in full, in the same run, and in full once more by the next sweep, in case
   the history is late.
3. Every bill is still read in full at least every 7 days, and all of them after `PAGES_VERSION` is
   raised, which a change to the parser or the snapshot must do.
4. Bills with a new action, the read an hour later, and retries stay full reads. A bill that fails is not
   taken as read.

## Consequence

An unchanged bill costs 1 request where it cost 2. By arithmetic, a calm day goes from about 5,540
requests to about 3,530, and stores about 330 history feeds and pages of each kind where it stored
2,340. Changes are found in the same run as before.

The replay compared the ends of each stretch, so a history that changed and changed back inside one would
not show. December also had few actions; the weekly full read is the guard for both.
