"""Reads the documents, cuts them into chunks and fills the database. Runs at every start of the pod."""
import sys
from pathlib import Path

import psycopg

from . import chunk, settings
from .models import Embedder


def load(folder: Path) -> list[chunk.Document]:
    return [chunk.parse(path.stem, path.read_text("utf-8")) for path in sorted(folder.glob("*.md"))]


def build(connection: psycopg.Connection, documents: list[chunk.Document], embed, split=chunk.by_heading) -> int:
    """Replaces the whole index in one transaction, so a search sees the old one or the new one."""
    pieces = [(doc, text) for doc in documents for text in split(doc)]
    vectors = embed([text for _, text in pieces])
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute((Path(__file__).with_name("schema.sql")).read_text("utf-8"))
        cursor.executemany("INSERT INTO documents VALUES (%s, %s, %s, %s, %s, %s, %s)",
                           [(d.id, d.title, d.kind, d.scope, d.updated, d.source, d.body) for d in documents])
        cursor.executemany(
            "INSERT INTO chunks (document, scope, body, embedding, length) "
            "VALUES (%s, %s, %s, %s::vector, 0)", [(d.id, d.scope, t, str(v)) for (d, t), v in zip(pieces, vectors)])
        cursor.execute("INSERT INTO postings SELECT t.lexeme, c.id, c.scope, cardinality(t.positions) "
                       "FROM chunks c, unnest(to_tsvector('english', c.body)) t")
        cursor.execute("UPDATE chunks SET length = (SELECT sum(occurrences) FROM postings WHERE chunk = chunks.id)")
    return len(pieces)


if __name__ == "__main__":
    found = load(settings.CORPUS)
    if not found:
        sys.exit(f"no documents in {settings.CORPUS}")
    with psycopg.connect(settings.INDEXER, autocommit=True) as db:
        print(f"indexed {len(found)} documents, {build(db, found, Embedder(settings.MODELS / 'embedder'))} chunks")
