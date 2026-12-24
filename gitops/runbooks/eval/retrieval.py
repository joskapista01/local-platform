"""Measures the search alone, without an agent or a language model: does the right document come back, and how far up?

  recall@3  share of the relevant documents among the first three, which is what the agent gets
  hit@1     how often the first document is a relevant one
  MRR       1 / position of the first relevant document, averaged

Usage: python3 -m eval.retrieval [--check] [--rerank] [-v]     needs the database and the models, see tests/run.sh
--rerank also measures a second model that sorts the found chunks again. It is not deployed, see README.md.
"""
import sys
import tomllib
from pathlib import Path

import psycopg
from rag import chunk, index, settings
from rag.fetch import download
from rag.models import Embedder, Model
from rag.search import Searcher

GOLDEN = Path(__file__).with_name("golden.toml")
SPLITS = {"fixed size": chunk.by_size, "heading": chunk.by_heading_plain, "heading + title": chunk.by_heading}
# ms-marco-MiniLM-L6-v2, Apache 2.0, at a fixed commit. 91 MB
RERANKER = "https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2/resolve/233902d25c440f23af6f7d6e94d2946bac0bee0a/"
RERANKER_FILES = {
    "model.onnx": ("onnx/model.onnx", "5d3e70fd0c9ff14b9b5169a51e957b7a9c74897afd0a35ce4bd318150c1d4d4a"),
    "tokenizer.json": ("tokenizer.json", "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66")}
FLOOR = {"recall@3": 0.85, "hit@1": 0.65}  # --check fails below. A little under what the deployed setup reached on 2026-12-24


class Reranker(Model):
    """A cross-encoder: it reads query and text together. Slower than comparing vectors, so only for a short list."""

    @classmethod
    def fetch(cls, folder: Path) -> "Reranker":
        folder.mkdir(parents=True, exist_ok=True)
        for name, (path, sha256) in RERANKER_FILES.items():
            if not (folder / name).exists():
                download(RERANKER + path, sha256, folder / name)
        return cls(folder, 512)

    def __call__(self, query: str, texts: list[str]) -> list[float]:
        scores, _ = self.run([(query, text) for text in texts])
        return scores[:, 0].tolist()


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
    rerank = Reranker.fetch(Path.home() / ".cache/local-platform-reranker") if "--rerank" in sys.argv else None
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
                if (split_name, mode) == ("heading + title", "hybrid"):
                    deployed = result
                parts = [measure(searcher, group, mode.split()[0])["recall@3"] for group in groups.values()]
                reader.rollback()
                print(f"| {split_name} | {mode} | " + " | ".join(
                    f"{v:.2f}" for v in (result["recall@3"], result["hit@1"], result["MRR"], *parts)) + " |")
                if "-v" in sys.argv:
                    print("   ", result["misses"])
    if "--check" in sys.argv:
        if low := [f"{k} {deployed[k]:.2f} < {v}" for k, v in FLOOR.items() if deployed[k] < v]:
            sys.exit("search got worse: " + ", ".join(low))


if __name__ == "__main__":
    main()
