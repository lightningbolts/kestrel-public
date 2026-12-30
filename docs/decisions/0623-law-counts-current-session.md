# 0623. Law counts use the newest started session with bills

## Context

K-594 (decision 0622) added `ml.law_counts` for the orders, hearings, and statutes map layers. Its
"current session" was the newest top-level session by start date. Open States seeds sessions ahead
of time, so in December 2026 Washington's current session was "2027-2028", which has no date and no
bills and counts from 1 January 2027. Washington's "hearings held this session" and "code sections
changed" read 0 on the live map, though 2,828 bills of 2025-2026 change the RCW.

## Decision

`kestrel_ml.dashboards.law` picks the newest top-level session that has started (`session_start`
on or before the legislature's own today) and has at least one bill that is not removed. That is
the rule `figure_session` already uses for bill figures, so the law columns describe the same
session the rest of the legislature table lists.

## Consequence

A seeded future session, or a started session with no bills yet, never replaces the session whose
bills are on the page. When a new session's first bills arrive, the next hourly run moves the
counts to it.
