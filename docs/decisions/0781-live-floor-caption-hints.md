# 0781 — Nationwide live chamber broadcast closed-caption early hints

## Context

Many US state legislatures publish official bill-history updates only hourly or once a day (for
example California, Ohio, Illinois, Florida, New Jersey, and Connecticut), even while their floor
proceedings are streamed live with official closed captions (HLS/WebVTT). Waiting for the next
official bill-history dump prevents clients from receiving sub-minute alerts when a chamber wraps
up a roll call or passes a bill to the executive branch.

Kestrel already has an early-hint pipeline (`core.early_actions` and
`kestrel_ingest.pipeline.early`) that emits early `action.added` alerts, tags non-official sources
with `"Not yet the official record"`, and automatically settles them without a duplicate alert
when the official action arrives.

## Decision

1. **53-jurisdiction chamber registry:** Add `services/ingest/src/kestrel_ingest/early_captions/`
   covering all 53 US jurisdictions (US Congress, 50 states, DC, and Puerto Rico — 104 chambers),
   recording each chamber's official broadcast portal, platform, timezone, and bill-prefix
   conventions (`HB`/`SB`, `AB`/`SB`, `HF`/`SF`, `LB`, `LD`, `A`/`S`, `H`/`S`, `HR`/`S`, `B`).
2. **Unofficial early hints:** Register `live-floor-captions` (`"Live chamber floor broadcast"`)
   in `pipeline.early.SOURCE_LABELS` and `_CHAMBER_DEDUPE_SOURCES`, intentionally **outside**
   `OFFICIAL_SOURCES` so every caption-derived alert carries `"Not yet the official record"`.
   Generalize `PASSAGE_CHAMBERS`, `FLOOR_CHAMBERS`, and `SETTLED_JURISDICTIONS` to all 53
   jurisdictions so official actions automatically settle any caption hint with zero duplicate
   alerts.
3. **High-precision WebVTT/HLS parsing:** Parse HLS `.m3u8` playlists (`EXT-X-PROGRAM-DATE-TIME`
   and recent `.vtt` segments) and WebVTT cues. Emit hints only on explicit presiding-officer
   closure phrases (passage, defeat, concurrence, refusal to concur, transmission to the governor)
   paired with a recent bill mention, clearing the cue window on bill transitions and after
   emission to prevent cross-bill bleed or debate false positives.
4. **Runtime stream configuration & polite operation:** Live HLS/WebVTT URLs are supplied at
   runtime via `KESTREL_CAPTION_STREAMS_JSON` or `KESTREL_CAPTION_STREAMS_FILE` (keyed by
   `chamber_id`). When no streams are configured (such as between sessions), the 1-minute cron job
   exits immediately with no network traffic. Every fetched caption payload is archived raw in R2
   and `ingest.raw_objects` first, unchanged SHA-256 hashes are skipped, and each chamber's first
   run is a silent backfill.
5. **Gavel-to-client latency benchmarking:** Store `occurred_at` (derived from the stream program
   time + cue end offset) in the event payload and fall back to `(payload->>'occurred_at')` in
   `benchmark/collect.py` so `/health` measures true gavel-to-detected and gavel-to-delivered
   latency for live caption hints.

## Consequence

- Any of the 104 US legislative chambers can deliver sub-minute floor-vote alerts as soon as its
  active HLS/WebVTT caption stream URL is configured, with automatic deduplication against the
  official bill-history adapter.
- Caption hints are always labeled `"Not yet the official record"` until confirmed by the
  official adapter, preventing confusion if a presiding officer's remark is misheard or revised.
