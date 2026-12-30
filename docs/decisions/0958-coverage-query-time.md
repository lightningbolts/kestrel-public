# 0958 The coverage query reads actions once and has its own time limit

- **Task:** K-1172
- **Date:** 2026-12-26

## Context

The nightly coverage job (decision 0265) counts every dashboard session in one statement. It last saved a grid on 2026-12-14. The database's 2 minute statement limit cancelled it on 2026-12-24, 25 and 26; the logs of the nights before are on the worker server, which is down. No new gap was recorded in that time. Timed on production on 2026-12-26 in a read-only transaction, the parts took about 146 seconds together: actions 82, vote casts 22, versions 22, sponsors 11, votes 10.

The actions part looked up each of 228,144 bills twice, once for whether it has an action and once for its last date.

## Decision

- Actions are read once and grouped by bill. On the same data this took 34 seconds and gave the same row for all 104 chambers. The whole query then took 75 seconds and returned all 2,557 cells.
- The measures query runs with its own 10 minute limit, set for that statement only and put back after it. The rest of the job keeps the connection's limit.

## Consequence

The job finishes again and has room to grow with the data. It still runs once a night, outside any web request.
