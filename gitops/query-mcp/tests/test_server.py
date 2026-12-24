"""The limits, without a cluster. tests/e2e.sh checks the same server against the real Loki and Prometheus."""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server


@pytest.fixture
def upstream(monkeypatch):
    """Records the queries, and answers with whatever the test puts into result."""
    seen = {"calls": [], "result": []}

    def fetch(base, path, **params):
        seen["calls"].append((base, path, params))
        return seen["result"] if path.endswith("series") else {"resultType": "matrix", "result": seen["result"]}
    monkeypatch.setattr(server, "fetch", fetch)
    return seen


def call(name, **arguments):
    answer = server.call(name, arguments, "run-1")
    return answer["isError"], answer["content"][0]["text"]


HOSTILE = ['"} or {namespace="argocd"', '\\"} |= "', "`} | {`", "x\n} {", '" or "', "\u2028", '\\']


@pytest.mark.parametrize("text", HOSTILE)
@pytest.mark.parametrize("field", ["contains", "matches"])
def test_search_text_cannot_change_the_selector(upstream, field, text):
    assert not call("search_logs", **{field: text})[0]
    query = upstream["calls"][0][2]["query"]
    operator = "|=" if field == "contains" else "|~"
    prefix = '{namespace="shop", source="pod"} ' + operator + " "
    assert query.startswith(prefix)
    quoted = query.removeprefix(prefix)
    assert re.fullmatch(r'"(?:[^"\\\n]|\\.)*"', quoted) and json.loads(quoted) == text


@pytest.mark.parametrize("arguments", [
    {"namespace": "argocd"}, {"pod": 'x", namespace="argocd'}, {"pod": "x\n"}, {"container": ".*"}, {"source": "all"},
    {"minutes": 100_000}, {"minutes": 0}, {"minutes": True}, {"minutes": "60"}, {"limit": 201}, {"contains": "x" * 301},
    {"contains": ["x"]}, {"end": "yesterday"}, {"source": "events", "pod": "x"}])
def test_bad_arguments_never_reach_loki(upstream, arguments):
    assert call("search_logs", **arguments)[0] and not upstream["calls"]


def test_metrics_go_only_to_the_label_proxy(upstream):
    call("query_metrics", promql="up", minutes=60)
    call("list_metrics")
    assert {base for base, _, _ in upstream["calls"]} == {server.PROMETHEUS} == {"http://127.0.0.1:9091"}


def test_answers_are_capped(upstream):
    upstream["result"] = [{"stream": {"pod": "p", "container": "c"}, "values": [[str(i), "x" * 9000] for i in range(200)]}]
    failed, text = call("search_logs", limit=200)
    assert not failed and len(text) < server.MAX_OUTPUT + 100 and "[cut" in text
    assert max(map(len, text.splitlines())) < server.MAX_LINE + 100
    upstream["result"] = [{"metric": {"pod": str(i)}, "values": [[0, "1"]] * 5} for i in range(50)]
    assert call("query_metrics", promql="x", minutes=5)[1].count("pod=") == server.MAX_SERIES


@pytest.mark.parametrize("minutes", [1, 60, server.MAX_MINUTES])
def test_points_per_series_are_capped(upstream, minutes):
    call("query_metrics", promql="x", minutes=minutes)
    params = upstream["calls"][0][2]
    assert (float(params["end"]) - float(params["start"])) / params["step"] < server.MAX_POINTS


def test_every_call_is_audited(upstream, capsys):
    call("search_logs", contains="oom")
    call("search_logs", namespace="argocd")
    call("drop_everything")
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(x["tool"], bool(x["refused_or_failed"])) for x in lines] == [
        ("search_logs", False), ("search_logs", True), ("drop_everything", True)]
    assert "oom" in lines[0]["arguments"] and lines[0]["run"] == "run-1"


def test_mcp_basics():
    assert server.answer({"method": "initialize", "params": {"protocolVersion": "1999"}}, "")[
        "result"]["protocolVersion"] == server.PROTOCOLS[0]
    assert {t["name"] for t in server.answer({"method": "tools/list"}, "")["result"]["tools"]} == set(server.TOOLS)
    assert server.answer({"method": "resources/list"}, "")["error"]["code"] == -32601
