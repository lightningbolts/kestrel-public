# 0441 Store Wisconsin Assembly paired members by name

## Context

Decision 0164 point 6 counted Wisconsin's paired members with Not voting and kept a non-zero
paired count in the reported counts, so that a real pair would fail the vote-sum check and be
seen. It was seen: in the 2025 session 23 of the 25 Assembly roll calls with `counts_match`
false carry a pair (checked in production 2026-12-02), and a false flag holds the vote's alerts
until a person checks it. The pair is not missing from the source. An Assembly roll call lists it
under the table ("PAIRED AYE: TITTL", "PAIRED NAY: RIVERA-WAGNER") and prints "PAIRED - 2" among
the counts. The parser read only the table, so the two members had no cast at all.
`core.vote_casts.position` already allows `paired_aye` and `paired_nay`, and the vote pages
already show them.

## Decision

1. The Assembly roll call parser reads each "PAIRED AYE:" and "PAIRED NAY:" line and stores
   every member named there as a `paired_aye` or `paired_nay` cast. The Senate's roll calls print
   no pairs in the 2025 session; they are unchanged.
2. The commit's count check knows the "paired" label: the paired casts must equal it exactly, and
   they are never put in the Not voting or other bucket. Aye and Nay stay exact.
3. `wi_legis.live --fill-casts` also reads a bill of the current biennium whose roll call
   reports a pair and has `counts_match` false, even when an earlier fill read it. Once the pair
   is stored the counts match and the bill leaves the list, so a second fill reads nothing. It is
   a `backfill` run: no events and no deliveries (rule 5).

This replaces 0164 point 6's handling of pairs. The rest of 0164 stands.

## Consequence

After the fill, the 23 paired Assembly votes of 2025 should hold 99 casts and match their
counts, leaving 2 Wisconsin Assembly mismatches to look at by hand. The 156 mismatched 2023
Assembly roll calls come from Open States, whose casts also lack the pairs. This adapter does not
read that biennium, so they stay as they are until a task reads it.
