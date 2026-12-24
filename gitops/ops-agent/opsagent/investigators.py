"""Investigator implementations: the real agent, and a scripted stand-in that costs nothing."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .models import REPORT_SCHEMA, InvestigatorError, Result, Task
from .shell import run

HOOK = Path(__file__).with_name("hook.py")
MIN_VERSION = (2, 1, 295)  # first version with onFailure: block on hooks

# What the claude process inherits. Everything else in the container stays out of its environment.
ENV = "PATH HOME LANG LC_ALL TMPDIR HTTPS_PROXY https_proxy NO_PROXY no_proxy NODE_EXTRA_CA_CERTS SSL_CERT_FILE".split()
CREDENTIAL = {"subscription": "CLAUDE_CODE_OAUTH_TOKEN", "gateway": "ANTHROPIC_AUTH_TOKEN"}


class ClaudeCode:
    """Runs the unmodified Claude Code CLI, with one hook deciding on every tool call."""

    def __init__(self, options: dict):
        self.options = options

    def executable(self) -> str:
        exe = shutil.which("claude")
        if not exe:
            raise InvestigatorError("claude is not on PATH")
        version = tuple(map(int, re.findall(r"\d+", run("claude", "--version"))[:3]))
        if version < MIN_VERSION:
            raise InvestigatorError(f"Claude Code {version} is too old, {MIN_VERSION} is needed")
        return exe

    def environment(self, kubeconfig: Path) -> dict:
        auth = self.options["auth"]
        name = CREDENTIAL.get(auth)
        if not name or not os.environ.get(name):
            raise InvestigatorError(f"auth is {auth!r}, but {name or 'no known credential'} is not set")
        env = {k: os.environ[k] for k in [*ENV, name] if k in os.environ}
        if auth == "gateway":
            if not self.options["base_url"]:
                raise InvestigatorError("auth is 'gateway', but base_url is empty")
            env["ANTHROPIC_BASE_URL"] = self.options["base_url"]
        return env | self.telemetry() | {"KUBECONFIG": str(kubeconfig), "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
                      "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}

    def telemetry(self) -> dict:
        """Events only: a run is too short for metrics, and the events hold its tokens, cost and tool results."""
        if not self.options.get("telemetry"):
            return {}
        run_id = os.environ.get("RUN_ID", "unknown")
        return {"CLAUDE_CODE_ENABLE_TELEMETRY": "1", "OTEL_LOGS_EXPORTER": "otlp", "OTEL_METRICS_EXPORTER": "none",
                "OTEL_TRACES_EXPORTER": "none", "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
                "OTEL_EXPORTER_OTLP_ENDPOINT": self.options["telemetry"], "OTEL_LOGS_EXPORT_INTERVAL": "1000",
                "OTEL_RESOURCE_ATTRIBUTES": f"k8s.namespace.name=ops-agent,k8s.job.name={run_id}",
                # Off by default. Written out, so that no later default can turn content on.
                "OTEL_LOG_USER_PROMPTS": "0", "OTEL_LOG_ASSISTANT_RESPONSES": "0", "OTEL_LOG_TOOL_DETAILS": "0",
                "OTEL_LOG_TOOL_CONTENT": "0", "OTEL_LOG_RAW_API_BODIES": "0"}

    def settings(self, task: Task) -> dict:
        hook = {"type": "command", "command": sys.executable, "timeout": 20, "onFailure": "block",
                "args": ["-I", str(HOOK), str(task.workdir), str(task.run_dir / "tools.jsonl")]}
        return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}}

    def mcp_servers(self) -> dict:
        run_id = {"X-Run-Id": os.environ.get("RUN_ID", "unknown")}  # for the audit logs of the servers
        urls = {"query": self.options.get("query_server"), "runbooks": self.options.get("runbook_server")}
        return {name: {"type": "http", "url": url, "headers": run_id} for name, url in urls.items() if url}

    def investigate(self, task: Task) -> Result:
        env = self.environment(task.kubeconfig)
        settings = task.run_dir / "settings.json"
        settings.write_text(json.dumps(self.settings(task), indent=2), "utf-8")
        mcp = task.run_dir / "mcp.json"
        mcp.write_text(json.dumps({"mcpServers": self.mcp_servers()}), "utf-8")
        command = [
            self.executable(), "-p",
            "--restricted",                     # ignore user and project settings, plugins and their hooks
            "--settings", str(settings),
            "--strict-mcp-config", "--mcp-config", str(mcp),  # no other MCP servers or connectors
            "--disable-slash-commands",
            "--tools", "Bash,Read,Edit",
            "--permission-mode", "dontAsk",     # whatever the hook does not allow is refused
            "--permission-prompts", "none",
            "--model", self.options["model"],
            "--max-turns", str(self.options["max_turns"]),
            "--no-session-persistence",
            "--output-format", "stream-json", "--verbose",
            "--json-schema", json.dumps(REPORT_SCHEMA),
        ]
        transcript = task.run_dir / "transcript.jsonl"
        with transcript.open("wb") as out, (task.run_dir / "stderr.log").open("wb") as err:
            try:
                subprocess.run(command, input=task.prompt.encode(), stdout=out, stderr=err, cwd=task.workdir,
                               env=env, timeout=self.options["timeout_seconds"])
            except subprocess.TimeoutExpired:
                raise InvestigatorError("the agent ran into the time limit") from None
        return self.parse(transcript.read_text("utf-8", errors="replace"))

    @staticmethod
    def parse(transcript: str) -> Result:
        final = None
        for line in transcript.splitlines():
            if line.startswith("{") and (event := json.loads(line)).get("type") == "result":
                final = event
        if final is None:
            raise InvestigatorError("the agent stopped without a result, see stderr.log")
        if final.get("is_error") or not final.get("structured_output"):
            raise InvestigatorError(f"the agent gave no report: {final.get('result') or final.get('subtype')}")
        stats = {k: final.get(k) for k in ("num_turns", "duration_ms", "total_cost_usd")}
        stats["refused_calls"] = len(final.get("permission_denials") or [])
        return Result(final["structured_output"], stats)


class Scripted:
    """No model. Reads the cluster with the agent's identity and applies the known answer to the oom fault."""

    def investigate(self, task: Task) -> Result:
        reason = run("kubectl", "--kubeconfig", task.kubeconfig, "get", "pods", "-n", task.namespace, "-o",
                     "jsonpath={..terminated.reason}")
        evidence = [{"command": "kubectl get pods", "finding": f"last termination reasons: {reason or 'none'}"}]
        report = {"action": "escalate", "root_cause": "Unknown to the scripted investigator", "evidence": evidence,
                  "confidence": "low", "change": "Look at the pod", "risk": "None", "suspicious_content": ""}
        manifest = task.workdir / "apps/shop/deployment.yaml"
        text = manifest.read_text("utf-8")
        if "OOMKilled" in reason and "memory: 64Mi" in text:
            manifest.write_text(text.replace("memory: 64Mi", "memory: 192Mi").replace("memory: 48Mi", "memory: 128Mi"),
                                "utf-8", newline="\n")
            report |= {"action": "fix", "confidence": "high", "root_cause": "The memory limit is below the cache size",
                       "change": "Restore the memory request and limit", "risk": "Higher memory use. Revert to undo."}
        return Result(report)


def build(cfg: dict):
    kind = cfg["investigator"]["kind"]
    if kind == "claude-code":
        return ClaudeCode(cfg["investigator"])
    if kind == "scripted":
        return Scripted()
    raise SystemExit(f"unknown investigator {kind}")
