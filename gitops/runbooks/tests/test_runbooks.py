"""Needs the database and the models: tests/run.sh starts and downloads them."""
import json
import re
from pathlib import Path

import psycopg
import pytest
from rag import chunk, index, settings
from rag.models import Embedder
from rag.search import Searcher, fuse
from rag.server import RESULTS, TOOLS, Service

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTS = index.load(ROOT / "corpus")


@pytest.fixture(scope="session")
def embed():
    return Embedder(settings.MODELS / "embedder")


@pytest.fixture(scope="session")
def service(embed):
    with psycopg.connect(settings.INDEXER, autocommit=True) as db:
        index.build(db, DOCUMENTS, embed)
    return Service(embed)


@pytest.fixture
def reader(service):
    with psycopg.connect(settings.READER) as connection:
        yield connection


def call(service, name, **arguments):
    answer = service.call(name, arguments, "run-1")
    return answer["isError"], answer["content"][0]["text"]


def test_every_file_is_deployed():
    text = (ROOT / "kustomization.yaml").read_text()
    for path in [*ROOT.glob("corpus/*.md"), *ROOT.glob("rag/*.*"), *ROOT.glob("db/*")]:
        assert str(path.relative_to(ROOT)) in text


def test_golden_questions_name_existing_documents():
    named = set(re.findall(r'"((?:rb|inc)-[a-z0-9-]+)"', (ROOT / "eval/golden.toml").read_text()))
    assert named <= {d.id for d in DOCUMENTS}


def test_chunks_fit_the_embedding_model(embed):
    for doc in DOCUMENTS:
        for text in chunk.by_heading(doc):
            assert text.startswith(doc.title)
            assert len(embed.tokenizer.encode(text, truncation=None, padding=None).ids) <= 256, text


def test_long_sections_overlap_and_lose_nothing():
    words = [f"w{i}" for i in range(400)]
    parts = [p.split() for p in chunk.windows(" ".join(words))]
    assert all(len(p) <= chunk.MAX_WORDS for p in parts) and set(sum(parts, [])) == set(words)
    assert parts[0][-30:] == parts[1][:30]


def test_vectors_carry_meaning(embed):
    a, b, c = embed(["The container ran out of memory", "OOM: not enough RAM", "Bake the cake for an hour"])
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
    assert dot(a, a) == pytest.approx(1, abs=1e-5) and dot(a, b) > dot(a, c) + 0.2


def test_fusion_prefers_agreement():
    assert fuse([1, 2, 3], [4, 2, 5])[0] == 2


def test_bm25_ranks_rare_terms_higher(reader):
    scores = dict(reader.execute("SELECT c.document, max(b.score) FROM bm25('KeyError memory', 50) b "
                                 "JOIN chunks c ON c.id = b.chunk GROUP BY c.document").fetchall())
    assert max(scores, key=scores.get) == "rb-shop-api-config"


def test_other_teams_are_invisible(service, reader):
    assert "payments" not in call(service, "search_runbooks", query="payments-api memory limit heap")[1]
    assert call(service, "read_runbook", id="rb-payments-memory") == (True, "no document with this id")
    for table in ("documents", "chunks", "postings"):
        assert reader.execute(f"SELECT count(*) FROM {table} WHERE scope = 'payments'").fetchone()[0] == 0
    assert reader.execute("SELECT count(*) FROM bm25('payments', 50)").fetchone()[0] == 0


@pytest.mark.parametrize("statement", [
    "DELETE FROM documents", "SET transaction_read_only = off; UPDATE documents SET scope = 'shop'",
    "SET ROLE indexer", "SET row_security = off; SELECT * FROM documents", "SET transaction_read_only = off; CREATE TABLE x ()",
    "SET transaction_read_only = off; DROP POLICY shop ON documents", "SELECT pg_read_file('/etc/passwd')",
    "COPY documents TO PROGRAM 'id'"])
def test_the_reader_can_only_read(reader, statement):
    with pytest.raises(psycopg.Error):
        reader.execute(statement)


@pytest.mark.parametrize("text", ["'; DROP TABLE chunks; --", "a & b | !c:*", "%s %(text)s", "\\\\\\", "((((", "🙂🙂🙂", "the of and"])
def test_strange_queries_are_only_text(service, text):
    failed, answer = call(service, "search_runbooks", query=text)
    assert not failed and answer


@pytest.mark.parametrize("name, arguments", [
    ("search_runbooks", {}), ("search_runbooks", {"query": "x"}), ("search_runbooks", {"query": "x" * 301}),
    ("search_runbooks", {"query": "abc", "scope": "payments"}), ("search_runbooks", {"query": "abc", "kind": "all"}),
    ("search_runbooks", {"query": "a\0bc"}), ("search_runbooks", {"query": ["abc"]}),
    ("read_runbook", {"id": "../secret"}), ("write_runbook", {"id": "rb-new"})])
def test_bad_calls_are_refused(service, name, arguments):
    assert service.call(name, arguments, "run-1")["isError"]


def test_answers_name_their_source(service):
    failed, text = call(service, "search_runbooks", query="invalid literal for int() 96MB", kind="incident")
    assert not failed and text.count("incident, updated ") == RESULTS and "runbook, updated" not in text
    assert "[inc-2026-12-24-cache-unit]" in text and "ops-agent-test-app/pull/7" in text


def test_short_documents_come_back_whole(service):
    text = call(service, "search_runbooks", query="log stops at cache 40/96 MB", kind="runbook")[1]
    assert "[rb-shop-api-memory]" in text and "may not go above 256Mi" in text


def test_every_call_is_audited(service, capsys):
    call(service, "search_runbooks", query="OOMKilled")
    call(service, "read_runbook", id="rb-payments-memory")
    first, second = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert first["documents"] and not first["refused_or_failed"] and first["run"] == "run-1"
    assert second["refused_or_failed"] and second["documents"] == []


def test_a_rebuild_replaces_everything(service, embed):
    with psycopg.connect(settings.INDEXER, autocommit=True) as db:
        before = db.execute("SELECT count(*) FROM chunks").fetchone()
        index.build(db, DOCUMENTS, embed)
        assert db.execute("SELECT count(*) FROM chunks").fetchone() == before


def test_mcp_basics(service):
    assert {t["name"] for t in service.answer({"method": "tools/list"}, "")["result"]["tools"]} == set(TOOLS)
    assert service.answer({"method": "resources/list"}, "")["error"]["code"] == -32601
    assert service.answer({"method": "tools/call", "params": {"name": "read_runbook", "arguments": ["x"]}}, "")["error"]
