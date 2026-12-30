# 0765 Policy matches from bill embeddings

- Date: 2026-12-14
- Task: K-857

## Context

Decision 0065 compares wording. Two legislatures can write different text about the same
policy. Section 9's first M3 pass finds candidates by meaning. Agreement on a subject says
nothing about the direction of a bill or how much wording it shares.

## Decision

Keep MinHash independent. Show separate “Similar policy” rows and dashed neutral “Same
subject” connections. Hide a shared-text pair in either direction, including when MinHash
finishes later. Keep the comparison page's wording scores separate.

**Dependency approved by the owner on 2026-12-14.** The root `embeddings` dependency group
(`pyproject.toml`, locked in `uv.lock`) adds [FastEmbed 0.9.1](https://pypi.org/project/fastembed/0.9.1/)
(Apache 2.0, 150.2 kB wheel), CPU ONNX Runtime (MIT, tens of MB depending on platform),
NumPy and tokenizer dependencies. Allow several hundred MB installed. The MIT
[BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) model has 384 dimensions.
[FastEmbed's quantized copy](https://github.com/qdrant/fastembed/blob/v0.9.1/fastembed/text/onnx_embedding.py)
is about 67 MB. No Torch, GPU, API key or paid inference. It downloads once, on the first run,
to FASTEMBED_CACHE_PATH (default /var/lib/kestrel/fastembed). No web or base install
includes the group: only the embed cron job runs `uv run --group embeddings`.

The worker crontab runs the embedding worker every 10 minutes (6 past and so on), up to 2,000
jobs a run, under its own lock and a database slot (`infra/cron/crontab`).

Queue a bounded backfill with the normalizer connection. Omit either filter for all
jurisdictions or no limit. The cron job drains the queue; to drain by hand, run the worker command with the
normalizer and ML URLs and the text worker's R2 settings.

```sh
.venv/bin/python -m kestrel_ingest.text.backfill --embed --jurisdiction wa --limit 1000
infra/worker/run.sh --group embeddings python -m kestrel_ingest.text.embeddings --limit 1000
```

Backfill inserts up to 1,000 jobs per transaction at priority 8. No events or deliveries.
The normalizer reads only embedding identity columns. The ML connection writes vectors,
rankings and recheck jobs together. Skip an unchanged version and model (k857-bge-small-v1).
Use the newest live version with text, its title and up to 350 whitespace-normalized words
from text_object_key. One 512-wordpiece window keeps CPU cost bounded. Long bills may
put important provisions beyond it.

Use the spec's uncalibrated cosine cutoff of 0.85. Display “Very close” at 0.95 and up,
“Close” otherwise. Search each jurisdiction group separately with iterative HNSW scans.
Keep up to ten per group, showing the five strongest policy edges in the graph.
The existing ml.bill_similarity stores unordered pairs keyed by a model id. The separate
ml.policy_matches stores directional ranks. Recheck former, incoming and new neighbors
when the vector changes. Rechecks do not fan out.

## Consequence

Local and CI pgvector 0.8.7 supports halfvec and iterative scans. At 440,000 bills,
776 bytes per halfvec(384) gives 326 MiB of vectors alone. Budget roughly 390–430 MiB
for the heap and primary key and 500–650 MiB for cosine HNSW at default M=16 including
another vector copy, graph links and page overhead. Rankings are additional, up to 8.8
million rows in the worst case. Check actual index sizes and recall before scaling up.
HNSW is approximate, especially for sparse jurisdictions.

**M3 evaluation remains open.** The script reads JSON with documents keyed by id, each
a [title, relative UTF-8 text or PDF path] pair, and pairs of [left id, right id, boolean].
The 12 smoke pairs use recorded texts, shortened titles and same-bill versions as positive
controls. They cannot establish cross-state accuracy. Supply a separate file of 200
hand-labeled pairs of distinct bills, including independently drafted positives and hard
negatives. Compare precision with binary word cosine on titles at 0.85 and report both
recalls. The script times warmed serial inference on one ONNX thread excluding extraction,
storage and SQL. Local throughput is unmeasured because FastEmbed was uncached and the
sandbox could not reach PyPI. Run the benchmark and optional license scan before rollout.
