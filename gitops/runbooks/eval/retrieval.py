"""Measures the search alone, without an agent or a language model: does the right document come back, and how far up?

  recall@3  share of the relevant documents among the first three, which is what the agent gets
  hit@1     how often the first document is a relevant one
  MRR       1 / position of the first relevant document, averaged

Usage: python3 -m eval.retrieval [--check]     needs the database and the models, see tests/run.sh
"""
import sys
import tomllib
from pathlib import Path

import psycopg
from rag import chunk, index, settings
from rag.models import Embedder, Reranker
from rag.search import Searcher

GOLDEN = Path(__file__).with_name("golden.toml")
SPLITS = {"fixed size": chunk.by_size, "heading": chunk.by_heading_plain, "heading + title": chunk.by_heading}
FLOOR = {"recall@3": 0.85, "hit@1": 0.65}  # --check fails below. A little under what the deployed setup reached on 2026-12-24


def measure(searcher: Searcher, queries: list[dict], mode: str) -> dict:
    recall = hit = reciprocal = 0.0
    misses = []
    for query in queries:
        relevant = set(query["relevant"])
        found = [h.document for h in searcher.search(query["text"], limit=10, mode=mode)]
        recall += len(relevant & set(found[:3])) / min(len(relevant), 3)
        hit += found[0] in relevant if found else 0
        reciprocal += next((1 / n for n, d in enumerate(found, 1) if d in relevant), 0)
        if not relevant & set(found[:3]):
            misses.append(query["text"])
    n = len(queries)
    return {"recall@3": recall / n, "hit@1": hit / n, "MRR": reciprocal / n, "misses": misses}


def main() -> None:
    queries = [q for q in tomllib.loads(GOLDEN.read_text("utf-8"))["query"] if q["relevant"]]
    groups = {"same words": [q for q in queries if not q.get("paraphrase")],
              "other words": [q for q in queries if q.get("paraphrase")]}
    embed = Embedder(settings.MODELS / "embedder")
    rerank = Reranker(settings.MODELS / "reranker") if (settings.MODELS / "reranker").exists() else None
    documents = index.load(settings.CORPUS)
    print(f"{len(queries)} questions, {len(documents)} documents\n")
    print("| Chunks | Search | recall@3 | hit@1 | MRR | " + " | ".join(f"recall@3, {g}" for g in groups) + " |")
    print("|---" * (5 + len(groups)) + "|")
    with psycopg.connect(settings.INDEXER, autocommit=True) as writer, psycopg.connect(settings.READER) as reader:
        for split_name, split in SPLITS.items():
            index.build(writer, documents, embed, split)
            for mode in ("bm25", "vector", "hybrid", *(["hybrid + rerank"] if rerank else [])):
                searcher = Searcher(reader, embed, rerank if "rerank" in mode else None)
                result = measure(searcher, queries, mode.split()[0])
                parts = [measure(searcher, group, mode.split()[0])["recall@3"] for group in groups.values()]
                reader.rollback()
                print(f"| {split_name} | {mode} | " + " | ".join(
                    f"{v:.2f}" for v in (result["recall@3"], result["hit@1"], result["MRR"], *parts)) + " |")
                if "-v" in sys.argv:
                    print("   ", result["misses"])
    if "--check" in sys.argv:  # the last line of the table is the deployed setup
        if low := [f"{k} {result[k]:.2f} < {v}" for k, v in FLOOR.items() if result[k] < v]:
            sys.exit("search got worse: " + ", ".join(low))


if __name__ == "__main__":
    main()
