"""MCP server: read-only search in runbooks and past incidents, for the ops agent.

It connects as the database role reader, which can only select, and only rows of its own namespace. Every call is one
line in the pod log. Same protocol as gitops/query-mcp: MCP over HTTP without sessions,
https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
"""
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg

from . import settings
from .models import Embedder, Reranker
from .search import Hit, Searcher

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26")
MAX_OUTPUT, MAX_REQUEST = 12_000, 64 * 1024
RESULTS = 3

TOOLS = {
    "search_runbooks": {
        "description": "Search the runbooks of this service and platform, and the notes of past incidents. Describe the "
                       "symptom in a few words, with exact error text if there is any. Returns up to "
                       f"{RESULTS} documents, long ones only in part. It always returns something, so check that a result fits.",
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
            "query": {"type": "string", "minLength": 3, "maxLength": 300},
            "kind": {"enum": ["runbook", "incident"], "description": "Only this kind. Default: both"}}}},
    "read_runbook": {
        "description": "A whole document, by the id that search_runbooks returned.",
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["id"], "properties": {
            "id": {"type": "string", "minLength": 3, "maxLength": 100, "pattern": "^[a-z0-9-]+$"}}}},
}


class ToolError(Exception):
    """Shown to the model, so that it can correct the call."""


def validate(arguments: dict, spec: dict) -> dict:
    properties = spec["properties"]
    if unknown := set(arguments) - set(properties):
        raise ToolError(f"unknown arguments: {', '.join(sorted(unknown))}")
    if missing := set(spec["required"]) - set(arguments):
        raise ToolError(f"missing arguments: {', '.join(sorted(missing))}")
    for name, value in arguments.items():
        rule = properties[name]
        if "enum" in rule:
            valid = value in rule["enum"]
        else:
            valid = (isinstance(value, str) and rule["minLength"] <= len(value) <= rule["maxLength"]
                     and "\0" not in value and re.fullmatch(rule.get("pattern", "(?s:.*)"), value))
        if not valid:
            raise ToolError(f"{name} is not valid, expected {json.dumps(rule)}")
    return arguments


def render(hit: Hit) -> str:
    source = f", source: {hit.source}" if hit.source else ""
    return f"[{hit.document}] {hit.kind}, updated {hit.updated}{source}\n{hit.text}"


class Service:
    def __init__(self, embed, rerank=None, dsn: str = settings.READER):
        self.embed, self.rerank, self.dsn = embed, rerank, dsn

    def run(self, name: str, arguments: dict) -> tuple[str, list[str]]:
        if name not in TOOLS:
            raise ToolError("unknown tool")
        args = validate(arguments, TOOLS[name]["inputSchema"])
        with psycopg.connect(self.dsn, connect_timeout=5) as connection:
            searcher = Searcher(connection, self.embed, self.rerank)
            if name == "read_runbook":
                hit = searcher.read(args["id"])
                if not hit:
                    raise ToolError("no document with this id")
                return f"{hit.title}\n{render(hit)}", [hit.document]
            hits = searcher.search(args["query"], RESULTS, args.get("kind"))
        return "\n\n---\n\n".join(map(render, hits)) or "no documents", [h.document for h in hits]

    def call(self, name: str, arguments: dict, run: str) -> dict:
        """Runs one tool and writes the audit line, also for refused and failed calls."""
        began, error, documents = time.monotonic(), None, []
        try:
            text, documents = self.run(name, arguments)
        except ToolError as err:
            text = error = str(err)[:1000]
        except Exception as err:  # a bug or a lost database must not end without an audit line
            text = error = f"internal error: {type(err).__name__}"
        print(json.dumps({"audit": "runbooks", "run": run, "tool": str(name)[:50],
                          "arguments": json.dumps(arguments)[:1000], "documents": documents,
                          "ms": round((time.monotonic() - began) * 1000), "refused_or_failed": error}), flush=True)
        return {"content": [{"type": "text", "text": text[:MAX_OUTPUT]}], "isError": error is not None}

    def answer(self, message: dict, run: str) -> dict:
        method, params = message.get("method"), message.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            return {"result": {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                               "capabilities": {"tools": {}}, "serverInfo": {"name": "runbooks", "version": "1"}}}
        if method == "ping":
            return {"result": {}}
        if method == "tools/list":
            return {"result": {"tools": [{"name": n, "annotations": {"readOnlyHint": True}} | t for n, t in TOOLS.items()]}}
        if method == "tools/call":
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return {"error": {"code": -32602, "message": "arguments must be an object"}}
            return {"result": self.call(params.get("name"), arguments, run)}
        return {"error": {"code": -32601, "message": "method not found"}}


def handler(service: Service):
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
                       | service.answer(message, run if re.fullmatch(r"run-[0-9a-f]{12}", run) else "unknown"))

        def log_message(self, *args):  # the audit lines are the log
            pass
    return Handler


if __name__ == "__main__":
    reranker = settings.MODELS / "reranker"
    service = Service(Embedder(settings.MODELS / "embedder"), Reranker(reranker) if reranker.exists() else None)
    print("ready", flush=True)
    ThreadingHTTPServer(("", 8000), handler(service)).serve_forever()
