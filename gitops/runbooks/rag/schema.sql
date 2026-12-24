-- Built from scratch by the indexer in one transaction. Everything here can be recreated from Git.
DROP TABLE IF EXISTS documents CASCADE;
DROP TABLE IF EXISTS chunks CASCADE;
DROP TABLE IF EXISTS postings CASCADE;

CREATE TABLE documents (
  id text PRIMARY KEY, title text NOT NULL, kind text NOT NULL, scope text NOT NULL, updated date NOT NULL,
  source text NOT NULL, body text NOT NULL);
CREATE TABLE chunks (
  id int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, document text NOT NULL REFERENCES documents, scope text NOT NULL,
  body text NOT NULL, embedding vector(384) NOT NULL, length int NOT NULL);
-- No vector index: with a few hundred chunks, comparing all of them is exact and takes about a millisecond.
CREATE TABLE postings (
  term text NOT NULL, chunk int NOT NULL REFERENCES chunks, scope text NOT NULL, occurrences int NOT NULL,
  PRIMARY KEY (term, chunk));

-- The database decides what the server can see, not the server's queries. Another team gets its own role and policy.
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE postings ENABLE ROW LEVEL SECURITY;
CREATE POLICY shop ON documents FOR SELECT TO reader USING (scope IN ('shop', 'shared'));
CREATE POLICY shop ON chunks FOR SELECT TO reader USING (scope IN ('shop', 'shared'));
CREATE POLICY shop ON postings FOR SELECT TO reader USING (scope IN ('shop', 'shared'));
GRANT SELECT ON documents, chunks, postings TO reader;

-- BM25, written out. A rare term counts more than a common one, the tenth occurrence adds less than the second, and a
-- long chunk gets no advantage. Postgres' own ts_rank does not know how rare a term is.
-- The caller's rights apply (SECURITY INVOKER is the default), so the statistics also cover only visible rows.
CREATE OR REPLACE FUNCTION bm25(query text, count int) RETURNS TABLE (chunk int, score float8)
LANGUAGE sql STABLE AS $$
  WITH terms AS (SELECT lexeme AS term FROM unnest(to_tsvector('english', query))),
       total AS (SELECT count(*)::float8 AS n, avg(length)::float8 AS average FROM chunks),
       hits AS (SELECT p.*, count(*) OVER (PARTITION BY p.term) AS frequency FROM postings p JOIN terms USING (term))
  SELECT h.chunk, sum(ln(1 + (n - frequency + 0.5) / (frequency + 0.5))
                      * h.occurrences * 2.2 / (h.occurrences + 1.2 * (0.25 + 0.75 * c.length / average))) AS score
  FROM hits h JOIN chunks c ON c.id = h.chunk CROSS JOIN total
  GROUP BY h.chunk ORDER BY score DESC, h.chunk LIMIT count
$$;
