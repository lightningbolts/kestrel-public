# K-92 appointed senators fixtures

Recorded once on 2026-11-25 (AGENTS.md rule 14). Tests never call a source.

The source is `legislators-current.yaml` from the unitedstates/congress-legislators repository, the file that `https://unitedstates.github.io/congress-legislators/legislators-current.yaml` publishes. Each file was read at one upstream commit through the GitHub contents API. It keeps two whole entries, byte for byte: Jon Husted (H001104, Ohio) and Ashley Moody (M001244, Florida). Both were appointed in January 2025 to seats filled by special election on 2026-11-03.

| File | Upstream commit | What it shows |
| --- | --- | --- |
| `appointees-2026-10-05.yaml` | `753b363e003312525174006e93932b11022ee078` (2026-10-05) | The version the production import read. Each senator has one term marked `how: appointment` and `end-type: special-election` that ends 2026-11-03, with no next term. |
| `appointees-2026-11-14.yaml` | `e078c2032341b2b3d59a17d13e1e556b59793d4e` (2026-11-14) | Moody has a new `how: special-election` term that starts 2026-11-04. Husted's appointed term now ends 2026-12-15. |
