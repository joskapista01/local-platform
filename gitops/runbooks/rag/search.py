"""Hybrid search: words (BM25) and meaning (vectors) each make a list, and rank fusion merges the two."""
from dataclasses import dataclass, replace

import psycopg

CANDIDATES = 20
WHOLE = 2500  # characters. Small chunks are found better, but "Symptoms" without "Fix" is of little use
FUSION = 60  # the usual constant of reciprocal rank fusion: a low rank in one list cannot win alone

WORDS = "SELECT chunk FROM bm25(%(text)s, %(count)s)"
MEANING = "SELECT id FROM chunks ORDER BY embedding <=> %(vector)s::vector, id LIMIT %(count)s"
ROWS = """SELECT c.id, d.id, d.title, d.kind, d.updated, d.source, c.body, d.body
          FROM chunks c JOIN documents d ON d.id = c.document WHERE c.id = ANY(%s)"""


@dataclass(frozen=True)
class Hit:
    document: str
    title: str
    kind: str
    updated: str
    source: str
    text: str


def fuse(*rankings: list[int]) -> list[int]:
    """Uses positions, not scores: a BM25 score and a cosine distance have no common scale."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0) + 1 / (FUSION + position)
    return sorted(scores, key=lambda item: (-scores[item], item))


class Searcher:
    def __init__(self, connection: psycopg.Connection, embed, rerank=None):
        self.connection, self.embed, self.rerank = connection, embed, rerank

    def ranking(self, text: str, mode: str) -> list[int]:
        def ids(query, **values):
            return [row[0] for row in self.connection.execute(query, values | {"count": CANDIDATES})]
        words = ids(WORDS, text=text) if mode != "vector" else []
        meaning = ids(MEANING, vector=str(self.embed([text])[0])) if mode != "bm25" else []
        return fuse(words, meaning)

    def search(self, text: str, limit: int = 3, kind: str | None = None, mode: str = "hybrid") -> list[Hit]:
        """The best documents, best first. Short ones whole, long ones only with the passage that was found."""
        order = self.ranking(text, mode)
        found = self.connection.execute(ROWS, (order,)).fetchall()
        rows = {row[0]: Hit(*row[1:4], str(row[4]), *row[5:7]) for row in found}
        whole = {row[1]: f"{row[2]}\n{row[7]}" for row in found if len(row[7]) <= WHOLE}
        if self.rerank and mode == "hybrid" and order:
            scores = dict(zip(order, self.rerank(text, [rows[i].text for i in order])))
            order = sorted(order, key=lambda i: -scores[i])
        best: dict[str, Hit] = {}
        for i in order:
            if kind in (None, rows[i].kind):
                best.setdefault(rows[i].document, rows[i])
        return [replace(h, text=whole.get(h.document, h.text)) for h in list(best.values())[:limit]]

    def read(self, document: str) -> Hit | None:
        row = self.connection.execute("SELECT id, title, kind, updated, source, body FROM documents WHERE id = %s",
                                      (document,)).fetchone()
        return Hit(*row[:3], str(row[3]), *row[4:]) if row else None
