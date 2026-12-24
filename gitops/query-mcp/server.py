"""MCP server with read-only Prometheus and Loki queries for one namespace. Used by the ops agent.

The caller cannot leave the namespace. For logs it never sends LogQL: it sends search terms, and this server writes the
query with a fixed selector. PromQL goes through prom-label-proxy, which puts the namespace into every selector.
Ranges, lines and characters are capped, and every call is one line in the pod log, which ends up in Loki.

MCP over HTTP without sessions: https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAMESPACE = os.environ.get("NAMESPACE", "shop")
LOKI = os.environ.get("LOKI", "http://loki.logs:3100")
PROMETHEUS = os.environ.get("PROMETHEUS", "http://127.0.0.1:9091")  # prom-label-proxy, never Prometheus itself
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26")

MAX_MINUTES = 24 * 60
MAX_LINES, MAX_LINE = 200, 500      # log lines, characters per line
MAX_SERIES, MAX_POINTS = 20, 30
MAX_OUTPUT = 20_000                 # characters per answer
MAX_REQUEST = 64 * 1024
MAX_UPSTREAM = 5_000_000

NAME = {"type": "string", "pattern": "^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 300}
WINDOW = {
    "minutes": {"type": "integer", "minimum": 1, "maximum": MAX_MINUTES, "default": 60,
                "description": "Length of the time range"},
    "end": {"type": "string", "maxLength": 40, "description": "End of the range, RFC 3339 in UTC. Default: now"},
}
FILTERS = {
    "source": {"enum": ["pods", "events"], "default": "pods",
               "description": "pods: container output. events: Kubernetes events, also those that kubectl no longer has"},
    "pod": NAME | {"description": "Exact pod name. Only for pods"},
    "container": NAME | {"description": "Exact container name. Only for pods"},
    "contains": TEXT | {"description": "Only lines with this text, upper and lower case matter"},
    "matches": TEXT | {"description": "Only lines that match this RE2 regular expression"},
}


def schema(required=(), **properties) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


TOOLS = {
    "search_logs": {
        "description": f"Log lines from namespace {NAMESPACE}, newest first, also from pods that are gone. "
                       "Kept for 7 days.",
        "inputSchema": schema(**FILTERS, **WINDOW, limit={
            "type": "integer", "minimum": 1, "maximum": MAX_LINES, "default": 50})},
    "count_logs": {
        "description": f"How many log lines of namespace {NAMESPACE} match, per pod and time step. "
                       "Shows when something started.",
        "inputSchema": schema(**FILTERS, **WINDOW)},
    "query_metrics": {
        "description": f"Runs PromQL. Only series of namespace {NAMESPACE} exist here. Without minutes: the value now. "
                       f"With minutes: up to {MAX_POINTS} points over the range. Prometheus keeps 6 hours.",
        "inputSchema": schema(["promql"], promql={"type": "string", "minLength": 1, "maxLength": 1000},
                              minutes=WINDOW["minutes"] | {"default": 0, "minimum": 0}, end=WINDOW["end"])},
    "list_metrics": {
        "description": f"Names of the metrics that exist for namespace {NAMESPACE}.",
        "inputSchema": schema()},
}


class ToolError(Exception):
    """Shown to the model, so that it can correct the call."""


def validate(arguments: dict, spec: dict) -> dict:
    """The few JSON Schema keywords used above. Returns the arguments with defaults filled in."""
    properties = spec["properties"]
    if not isinstance(arguments, dict):
        raise ToolError("arguments must be an object")
    if unknown := set(arguments) - set(properties):
        raise ToolError(f"unknown arguments: {', '.join(sorted(unknown))}")
    if missing := set(spec["required"]) - set(arguments):
        raise ToolError(f"missing arguments: {', '.join(sorted(missing))}")
    for name, value in arguments.items():
        rule = properties[name]
        if "enum" in rule:
            valid = value in rule["enum"]
        elif rule["type"] == "integer":
            valid = type(value) is int and rule["minimum"] <= value <= rule["maximum"]
        else:
            valid = (isinstance(value, str) and rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", 253)
                     and re.fullmatch(rule.get("pattern", "(?s:.*)"), value))
        if not valid:
            raise ToolError(f"{name} is not valid, expected {json.dumps(rule)}")
    return {n: r["default"] for n, r in properties.items() if "default" in r} | arguments


def fetch(base: str, path: str, **params) -> dict:
    url = f"{base}{path}?{urllib.parse.urlencode(params, doseq=True)}"
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            body = response.read(MAX_UPSTREAM + 1)
    except urllib.error.HTTPError as err:
        raise ToolError(f"query refused: {err.read(500).decode(errors='replace')}") from None
    except OSError as err:
        raise ToolError(f"backend not reachable: {err}") from None
    if len(body) > MAX_UPSTREAM:
        raise ToolError("too much data, use a shorter range or a narrower query")
    return json.loads(body)["data"]


def window(args: dict) -> tuple[float, float]:
    end = time.time()
    if "end" in args:
        try:
            parsed = datetime.fromisoformat(args["end"])
        except ValueError:
            raise ToolError("end is not an RFC 3339 time, for example 2026-01-31T12:00:00Z") from None
        end = min(end, (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp())
    return end - args["minutes"] * 60, end


def clock(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def selector(args: dict) -> str:
    """LogQL with a fixed namespace. Everything from the caller is a quoted string, so it cannot add a selector."""
    source = {"pods": "pod", "events": "event"}[args["source"]]
    labels = {"namespace": NAMESPACE, "source": source}
    for name in ("pod", "container"):
        if name in args:
            if source == "event":
                raise ToolError(f"{name} works only with source pods. For events, use contains")
            labels[name] = args[name]
    query = "{" + ", ".join(f"{k}={json.dumps(v)}" for k, v in labels.items()) + "}"
    if "contains" in args:
        query += f" |= {json.dumps(args['contains'], ensure_ascii=False)}"
    if "matches" in args:
        query += f" |~ {json.dumps(args['matches'], ensure_ascii=False)}"
    return query


def event_text(line: str) -> str:
    try:
        e = json.loads(line)
        return f"{e.get('type')} {e.get('kind')}/{e.get('name')} {e.get('reason')}: {e.get('msg')}"
    except (ValueError, AttributeError):
        return line


def search_logs(args: dict) -> str:
    start, end = window(args)
    data = fetch(LOKI, "/loki/api/v1/query_range", query=selector(args), start=f"{start:.0f}", end=f"{end:.0f}",
                 limit=args["limit"], direction="backward")
    lines = sorted(((int(ts), stream["stream"], text) for stream in data["result"] for ts, text, *_ in stream["values"]),
                   key=lambda x: x[0], reverse=True)
    out = [f"{len(lines)} lines, {clock(start)} to {clock(end)}, newest first"
           + (". The limit cut older lines" if len(lines) == args["limit"] else "")]
    for ts, labels, text in lines:
        event = args["source"] == "events"
        where = "" if event else f"{labels.get('pod')}/{labels.get('container')} "
        text = (event_text(text) if event else text).rstrip().replace("\n", " ")
        out.append(f"{clock(ts / 1e9)} {where}{text[:MAX_LINE]}{'...' if len(text) > MAX_LINE else ''}")
    return "\n".join(out)


def series(result: list[dict]) -> str:
    if not result:
        return "no data"
    out = [f"{len(result)} series" + (f", the first {MAX_SERIES} shown" if len(result) > MAX_SERIES else "")]
    for item in result[:MAX_SERIES]:
        labels = ", ".join(f"{k}={v}" for k, v in sorted(item["metric"].items()) if k not in ("job", "instance", "uid"))
        points = item["values"] if "values" in item else [item["value"]]
        out.append(f"{{{labels}}}\n  " + "  ".join(f"{clock(float(ts))[11:19]}={value}" for ts, value in points))
    return "\n".join(out)


def step(start: float, end: float) -> int:
    return max(15, int((end - start) / (MAX_POINTS - 1)) + 1)


def count_logs(args: dict) -> str:
    start, end = window(args)
    seconds = step(start, end)
    by = "pod" if args["source"] == "pods" else "namespace"
    query = f"sum by ({by}) (count_over_time({selector(args)} [{seconds}s]))"
    return f"Lines per {seconds} s, times are the end of each step, steps without lines are left out\n" + series(fetch(
        LOKI, "/loki/api/v1/query_range", query=query, start=f"{start:.0f}", end=f"{end:.0f}", step=seconds)["result"])


def query_metrics(args: dict) -> str:
    start, end = window(args)
    if args["minutes"]:
        data = fetch(PROMETHEUS, "/api/v1/query_range", query=args["promql"], start=f"{start:.0f}", end=f"{end:.0f}",
                     step=step(start, end), timeout="15s")
    else:
        data = fetch(PROMETHEUS, "/api/v1/query", query=args["promql"], time=f"{end:.0f}", timeout="15s")
    if data["resultType"] in ("scalar", "string"):
        return str(data["result"][1])
    if any(len(item.get("values", [])) > MAX_POINTS for item in data["result"]):
        raise ToolError("a range selector needs a function around it, for example increase(metric[5m])")
    return series(data["result"])


def list_metrics(args: dict) -> str:
    found = fetch(PROMETHEUS, "/api/v1/series", **{"match[]": '{__name__=~".+"}'}, start=f"{time.time() - 3600:.0f}")
    return "\n".join(sorted({item["__name__"] for item in found})) or "no metrics"


def call(name: str, arguments: dict, run: str) -> dict:
    """Runs one tool and writes the audit line, also for refused and failed calls."""
    began, error = time.monotonic(), None
    try:
        if name not in TOOLS:
            raise ToolError("unknown tool")
        text = globals()[name](validate(arguments, TOOLS[name]["inputSchema"]))
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n[cut: the answer was too long, narrow the query]"
    except ToolError as err:
        text = error = str(err)[:1000]
    except Exception as err:  # a bug or a surprising answer must not end without an audit line
        text = error = f"internal error: {type(err).__name__}"
    print(json.dumps({"audit": "query", "run": run, "tool": str(name)[:50], "arguments": json.dumps(arguments)[:2000],
                      "ms": round((time.monotonic() - began) * 1000), "characters": len(text), "refused_or_failed": error}),
          flush=True)
    return {"content": [{"type": "text", "text": text}], "isError": error is not None}


def answer(message: dict, run: str) -> dict:
    method, params = message.get("method"), message.get("params") or {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"result": {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                           "capabilities": {"tools": {}}, "serverInfo": {"name": "query-mcp", "version": "1"}}}
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {"tools": [{"name": n, "annotations": {"readOnlyHint": True}} | t for n, t in TOOLS.items()]}}
    if method == "tools/call":
        return {"result": call(params.get("name"), params.get("arguments") or {}, run)}
    return {"error": {"code": -32601, "message": "method not found"}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def reply(self, status: int, body: dict | None = None) -> None:
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        if data:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if status >= 400:
            self.close_connection = True  # the request body may be unread
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(200 if self.path == "/healthz" else 405)

    def do_POST(self):
        length = self.headers.get("Content-Length", "")
        if self.path != "/mcp" or self.headers.get("Origin"):  # no browser is a client here
            return self.reply(403)
        if not length.isdigit() or int(length) > MAX_REQUEST:
            return self.reply(413)
        try:
            message = json.loads(self.rfile.read(int(length)))
            if not isinstance(message, dict) or not isinstance(message.get("params") or {}, dict):
                raise ValueError
        except ValueError:
            return self.reply(400)
        if "id" not in message:  # a notification
            return self.reply(202)
        run = self.headers.get("X-Run-Id", "")
        self.reply(200, {"jsonrpc": "2.0", "id": message["id"]}
                   | answer(message, run if re.fullmatch(r"run-[0-9a-f]{12}", run) else "unknown"))

    def log_message(self, *args):  # the audit lines are the log
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("", 8000), Handler).serve_forever()
