"""Score labeled policy pairs and time warmed, serial embedding on one CPU thread."""

import argparse
import json
import math
import re
from pathlib import Path
from time import perf_counter

from kestrel_ingest.text.embeddings import THRESHOLD, Bge, prefix
from kestrel_ingest.text.pdf_lines import extract_text

FIXTURE = Path(__file__).resolve().parents[1] / "services/ingest/tests/fixtures/policy_pairs.json"


def load(path: Path) -> tuple[dict[str, tuple[str, str]], list[tuple[str, str, bool]]]:
    data = json.loads(path.read_text())
    docs = {}
    for key, (title, file) in data["documents"].items():
        p = path.parent / file
        body = extract_text(p.read_bytes()).text if p.suffix == ".pdf" else p.read_text()
        docs[key] = title, body
    return docs, data["pairs"]


def metrics(results: list[tuple[bool, bool]]) -> tuple[float, float]:
    hits = sum(actual and predicted for actual, predicted in results)
    return (hits / max(1, sum(p for _, p in results)), hits / max(1, sum(a for a, _ in results)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, nargs="?", default=FIXTURE)
    docs, pairs = load(parser.parse_args().fixture)
    titles = {key: set(re.findall(r"\w+", title.lower())) for key, (title, _) in docs.items()}
    model = Bge()
    model.embed("Warm up")
    start = perf_counter()
    vectors = {key: model.embed(prefix(*doc)) for key, doc in docs.items()}
    print(f"{len(docs) / (perf_counter() - start):.2f} texts/s, one ONNX thread, {len(docs)} texts")
    title_results = []
    policy_results = []
    for a, b, actual in pairs:
        x, y = titles[a], titles[b]
        title_score = len(x & y) / math.sqrt(len(x) * len(y))
        u, v = vectors[a], vectors[b]
        cosine = math.sumprod(u, v) / math.sqrt(math.sumprod(u, u) * math.sumprod(v, v))
        title_results.append((actual, title_score >= THRESHOLD))
        policy_results.append((actual, cosine >= THRESHOLD))
    for label, results in [("title", title_results), ("BGE", policy_results)]:
        precision, recall = metrics(results)
        print(f"{label} on {len(pairs)} pairs: precision {precision:.3f}, recall {recall:.3f}")


if __name__ == "__main__":
    main()
