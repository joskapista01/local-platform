# query-mcp

Gives the ops agent read-only log and metric queries over time, for the namespace `shop` and nothing else. It is one
Python file without dependencies, mounted into the stock image, next to
[prom-label-proxy](https://github.com/prometheus-community/prom-label-proxy).

| Tool | Answers |
|---|---|
| `search_logs` | Which lines or events, also of pods that are gone |
| `count_logs` | When did it start, how often |
| `query_metrics` | PromQL: memory, CPU, restarts, limits |
| `list_metrics` | Which metrics exist |

## Limits

| Limit | How |
|---|---|
| Only `shop`, logs | The caller sends search terms, never LogQL. The server writes the selector and quotes the terms |
| Only `shop`, metrics | prom-label-proxy parses the PromQL and puts `namespace="shop"` into every selector. A query that names another namespace is refused. It listens inside the pod only |
| Size | 24 hours, 200 lines of 500 characters, 20 series of 30 points, 20,000 characters per answer |
| Callers | A network policy lets in only runs of the ops agent. There is no login |
| Audit | One log line per call, with run, tool, arguments and result size. In Grafana: `{namespace="query-mcp"}` |

The run id in the audit line comes from the caller. It is for reading along, not proof of identity.

## Why not mcp-grafana

[mcp-grafana](https://github.com/grafana/mcp-grafana) is the maintained server for this, and can be limited to reading. But
it takes free LogQL, and Grafana's open-source edition cannot limit a user to some labels, so the namespace would be up
to the prompt. It also needs a Grafana token. Loki 4.0 is announced with
[label-based access](https://grafana.com/docs/loki/next/operations/lbac/). Once it is released, compare again.

`python3 -m pytest gitops/query-mcp` tests the limits without a cluster, `tests/e2e.sh` with one.
