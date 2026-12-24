# runbooks

Search in runbooks and past incidents for the ops agent: retrieval-augmented generation (RAG), small enough to read in one
sitting. The agent asks "have we seen this before?", and how the app is meant to run.

**Off by default.** The server runs, but the agent uses it only when `runbook_server` is set in
[config.toml](../ops-agent/config/config.toml). The evals in ai-stack, `labs/003-runbook-rag-evals`, compare both.

```mermaid
flowchart LR
  docs[corpus/*.md] -- one chunk per section --> embed1[embedding model]
  subgraph pod[one pod, no way out]
    embed1 -- vectors and words --> pg[(Postgres + pgvector)]
    q[question] --> bm25[BM25: same words] --> fuse[rank fusion]
    q --> vec[vectors: same meaning] --> fuse
    pg --- bm25 & vec
    fuse --> top[3 documents]
  end
  agent[ops agent] -- MCP --> q
  top --> agent
```

| Tool | Answers |
|---|---|
| `search_runbooks` | The 3 documents that fit a symptom best |
| `read_runbook` | One document by its id, for those too long to come back whole |

## How the search works

| Step | Choice | Why |
|---|---|---|
| Chunks | One per section, with the title of the document in front | "Fix" alone does not say what it fixes. The biggest gain in the table below |
| Words | BM25, 10 lines of SQL in [schema.sql](rag/schema.sql) | Finds `KeyError` and `ORDER_NOTE`, which mean nothing to an embedding model |
| Meaning | all-MiniLM-L6-v2, 384 numbers per chunk, on the CPU | Finds "too much RAM" when the document says "over the memory limit" |
| Merge | Reciprocal rank fusion | The two scores have no common scale, positions do |
| Answer | The whole document if it is short | Small chunks are found better, but the agent needs the fix, not only the symptom |

No vector index such as HNSW: comparing 50 chunks one by one is exact and takes no time. It starts to matter at tens of
thousands. For BM25 at that size, use an extension such as [pg_textsearch](https://www.tigerdata.com/blog/pg-textsearch-bm25-full-text-search-postgres).

## How well it finds things

39 questions with known answers ([golden.toml](eval/golden.toml)), 20 documents, 2026-12-24. recall@3 is the share of the
right documents among the three that the agent gets. 12 of the questions avoid the words of the documents on purpose.

| Chunks | Search | recall@3 | First is right | recall@3, same words | recall@3, other words |
|---|---|---|---|---|---|
| fixed size | hybrid | 0.83 | 0.72 | 0.93 | 0.62 |
| heading | hybrid | 0.81 | 0.67 | 0.87 | 0.67 |
| heading + title | BM25 only | 0.81 | 0.67 | **0.98** | 0.42 |
| heading + title | vectors only | 0.90 | 0.69 | 0.89 | **0.92** |
| **heading + title** | **hybrid** | **0.90** | **0.69** | 0.94 | 0.79 |
| heading + title | hybrid + reranker | 0.91 | 0.92 | 0.94 | 0.83 |

- **BM25 and vectors fail on different questions.** Hybrid is never the best at one kind, but has no weak side.
- **Here it only ties with vectors alone.** With 20 documents a single question moves a number by 2 to 3 points, so do not read more into it.
- **The reranker is measured, but not deployed.** A second model reads the question with each of the 20 best chunks and sorts
  them again. It puts the right document first in 9 more questions and in none less. But the agent gets three documents, and
  those stay nearly the same. The price is about 300 ms instead of 7 ms per search, and 400 MB more memory on top of about 200 MB.
  Its score also cannot say "nothing fits": questions without an answer score as high as some with one. Worth another look
  when documents are too long to return three.
- The same person wrote documents and questions, which flatters every row. Add real questions from the audit log.

CI fails if the deployed setup drops below 0.85 for recall@3 or 0.65 for the first place. That is a little under today's
values, to catch a change that makes it worse. It is not a quality goal.

## Limits

| Risk | Control |
|---|---|
| The agent changes a document | The server's database role can only select. The documents come from Git, and a restart rebuilds the index |
| The agent reads documents of another team | Row-level security: the role sees only the scopes `shop` and `shared`. A document of a made-up team `payments` is in the index to test it |
| A stolen database password | There is none. Database and server share a Unix socket, and Postgres checks the user id of the process |
| Data leaves the pod | It has no way out, not even DNS. Only a separate Job downloads packages and models, with pinned checksums |
| Other callers | A network policy lets in only runs of the ops agent. There is no login |
| Audit | One log line per call, with run, arguments and the documents returned. In Grafana: `{namespace="runbooks"}` |

**A document can still mislead the agent.** Whoever can merge here can steer it ([memory poisoning](https://genai.owasp.org/agentic-applications-2026/asi06-memory-context-poisoning/)
in the OWASP list). So nothing writes incidents into the index by itself, least of all the agent: a person merges them.
The gate and your review of the pull request stay the last line.

## Add a document

Add a file to `corpus/` and to `kustomization.yaml`, with the fields `title`, `kind` (`runbook` or `incident`), `scope`
(`shop` or `shared`) and `updated`. Use `##` sections of at most 150 words. Add two or three questions to
`eval/golden.toml` before you look at the results.

The runbooks were written for the lab. Incidents with a link as `source` happened, those marked `example` did not.

## Tests

`gitops/runbooks/tests/run.sh` starts a database in Docker, tests the limits, and prints the full table above
(`--rerank` adds the reranker, a download of 91 MB from Hugging Face).
`tests/e2e.sh` checks login, network rules and row-level security in the cluster.

## Sources (checked 2026-12-24)

- Chunk context, hybrid search and reranking: https://www.anthropic.com/engineering/contextual-retrieval
- The reranker, ms-marco-MiniLM-L6-v2: https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2
- pgvector: https://github.com/pgvector/pgvector
- Peer authentication: https://www.postgresql.org/docs/18/auth-peer.html
- Row-level security: https://www.postgresql.org/docs/18/ddl-rowsecurity.html
