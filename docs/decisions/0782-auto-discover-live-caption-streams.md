# 0782 — Automatic live caption stream discovery for in-session chambers

## Context

Decision 0781 (`K-876`) added a 53-jurisdiction (104-chamber) live floor closed-caption early-hint
engine (`kestrel_ingest.early_captions`), but required operators to manually set active HLS/WebVTT
URLs in `KESTREL_CAPTION_STREAMS_JSON` or `KESTREL_CAPTION_STREAMS_FILE`. Legislative broadcast
streams start, stop, and rotate URLs throughout a session, so manual URL maintenance would leave
chambers unmonitored unless operators updated `worker.env` continuously.

## Decision

1. **In-session auto-discovery (`early_captions/discover.py`):** During each 1-minute `run_all()`
   invocation, query `core.sessions` via `fast.live.in_session()` to identify which jurisdictions
   are currently in session. For every chamber in an active session without an explicit override in
   `KESTREL_CAPTION_STREAMS_JSON` / `KESTREL_CAPTION_STREAMS_FILE`, politely inspect its official
   `portal_url` (respecting `robots.txt` and 1 req/s per host) to extract live WebVTT tracks
   (`<track src="*.vtt">`, `.vtt` URLs) or HLS subtitle playlists (`#EXT-X-MEDIA:TYPE=SUBTITLES`
   inside `.m3u8` master manifests).
2. **15-minute persistent cache & automatic invalidation:** Cache discovered URLs (including
   negative results when a chamber is not broadcasting) in
   `KESTREL_RATE_DIR/caption-streams-discovered.json` for 15 minutes so broadcast portals are
   never polled every minute. If a cached stream URL fails (e.g. HTTP 404/410 when a broadcast
   ends or rotates), invalidate that chamber's cache entry immediately so the next run
   re-discovers it.
3. **Zero manual configuration required:** Explicit `KESTREL_CAPTION_STREAMS_JSON` /
   `KESTREL_CAPTION_STREAMS_FILE` entries continue to work as optional overrides when a chamber
   needs a pinned URL.

## Consequence

- Live chamber caption hints activate automatically whenever any of the 53 US jurisdictions enters
  session and publishes a WebVTT or HLS subtitle stream on its official broadcast portal, with no
  manual `worker.env` edits or code deploys.
- Out-of-session jurisdictions issue zero portal requests.
