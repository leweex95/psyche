"""Evaluate a retrieval ranking candidate on the existing synthetic retrieval corpus."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from psyche.memory.retriever import rank_memories  # noqa: E402

DATASET = ROOT / "evals" / "retrieval_dataset.json"


def evaluate(data, strategy):
    rows = [(m["id"], m["category"], m["statement"], "user_confirmed", 3, 0.9,
             "approved", m["id"], "2025-01-01T00:00:00+00:00", 1, 0.0)
            for m in data["memories"]]
    cases = []
    for query in data["queries"]:
        ranked = [r[0] for r in rank_memories(
            rows, query["query"], now=datetime(2026, 1, 1, tzinfo=timezone.utc),
            relevance_strategy=strategy)]
        relevant = set(query["relevant_memory_ids"])
        distractors = set(query["distractor_memory_ids"])
        positions = [i + 1 for i, item in enumerate(ranked) if item in relevant]
        cases.append({"query_id": query["id"], "language": query["language"],
                      "recall_at_1": len(relevant.intersection(ranked[:1])) / len(relevant),
                      "recall_at_3": len(relevant.intersection(ranked[:3])) / len(relevant),
                      "reciprocal_rank": 1 / min(positions) if positions else 0,
                      "distractor_at_3": len(distractors.intersection(ranked[:3]))})
    keys = ("recall_at_1", "recall_at_3", "reciprocal_rank", "distractor_at_3")
    return {"aggregate": {k: sum(c[k] for c in cases) / len(cases) for k in keys},
            "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = DATASET.read_bytes()
    data = json.loads(raw)
    baseline = evaluate(data, "token")
    candidate = evaluate(data, "token_char")
    a, b = baseline["aggregate"], candidate["aggregate"]
    directions = {"recall_at_1": 1, "recall_at_3": 1, "reciprocal_rank": 1, "distractor_at_3": -1}
    changes = [(b[k] - a[k]) * d for k, d in directions.items()]
    report = {"dataset_sha256": hashlib.sha256(raw).hexdigest(), "dataset_version": data["version"],
              "baseline": baseline, "candidate": candidate,
              "retain": all(v >= 0 for v in changes) and any(v > 0 for v in changes),
              "limitations": ["Uniform synthetic metadata and full candidate pool",
                              "No FTS, embedding, or independent human review measured"]}
    content = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(content + "\n", encoding="utf-8")
    print(json.dumps({"baseline": a, "candidate": b, "retain": report["retain"]}))


if __name__ == "__main__":
    main()
