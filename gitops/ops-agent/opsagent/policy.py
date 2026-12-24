"""Decides whether one tool call may run. Pure functions, no I/O, deny by default.

A prefix rule such as Bash(kubectl get *) is not enough: `kubectl get secrets --kubeconfig ~/.kube/config` matches it
and leaves the lab cluster. So flags are an allowlist too.
"""
import re
import shlex
from pathlib import Path

VERBS = {"get", "describe", "logs"}
BOOL_FLAGS = {"-A", "-p", "--all-namespaces", "--previous", "--show-labels", "--no-headers", "--timestamps",
              "--all-containers", "--prefix", "--ignore-not-found"}
VALUE_FLAGS = {"-n", "-l", "-o", "-c", "--namespace", "--selector", "--output", "--container", "--tail", "--since",
               "--field-selector", "--sort-by", "--limit-bytes"}
# Read-only by design, and gitops/query-mcp checks the arguments and the namespace itself. By name, so a tool that is
# added to the server later is refused until it is listed here.
QUERIES = {f"mcp__query__{name}" for name in ("search_logs", "count_logs", "query_metrics", "list_metrics")}
QUERIES |= {f"mcp__runbooks__{name}" for name in ("search_runbooks", "read_runbook")}  # gitops/runbooks, read-only too
OUTPUTS = re.compile(r"(json|yaml|wide|name|jsonpath=.*|custom-columns=.*)", re.S)
HINT = "Run one plain kubectl get, describe or logs command."


def check_kubectl(command: str) -> str | None:
    """Returns the reason for a refusal, or None when the command is allowed."""
    if re.search(r"[\n\r\\`$!]", command):
        return f"Newlines, backslashes, backticks, $ and ! are not allowed. {HINT}"
    unquoted = re.sub(r"'[^']*'|\"[^\"]*\"", "Q", command)
    if re.search(r"[;&|<>(){}\[\]*?~#'\"]", unquoted):
        return f"Pipes, redirects, chains and globs are not allowed. {HINT}"
    try:
        words = shlex.split(command)
    except ValueError as err:
        return f"Cannot parse the command: {err}"
    if len(words) < 2 or words[0] != "kubectl" or words[1] not in VERBS:
        return f"Only kubectl {', '.join(sorted(VERBS))} is allowed, with the verb first. {HINT}"

    args = iter(words[2:])
    for arg in args:
        if not arg.startswith("-"):
            continue
        if arg in BOOL_FLAGS:
            continue
        if arg.startswith("--"):
            flag, has_value, value = arg.partition("=")
        else:
            flag, value = arg[:2], arg[2:].removeprefix("=")
            has_value = value
        if flag not in VALUE_FLAGS:
            return f"Flag {flag} is not on the allowlist."
        if not has_value:
            value = next(args, "")
        if flag in ("-o", "--output") and not OUTPUTS.fullmatch(value):
            return f"Output format {value!r} is not on the allowlist."
    return None


def check(tool: str, tool_input: dict, workdir: Path, editable: str = "apps") -> str | None:
    if tool == "Bash":
        if tool_input.get("run_in_background"):
            return "Background commands are not allowed."
        return check_kubectl(tool_input.get("command", ""))
    if tool in ("Read", "Edit"):
        root = workdir.resolve()
        path = (root / tool_input.get("file_path", "")).resolve()  # also follows symlinks
        if tool == "Read" and path.is_relative_to(root) and not path.is_relative_to(root / ".git"):
            return None
        if tool == "Edit" and path.is_relative_to(root / editable) and path.is_file():
            return None
        return ("Only files in this repository can be read." if tool == "Read"
                else f"Only existing files under {editable}/ can be edited.")
    if tool in QUERIES:
        return None
    if tool == "StructuredOutput":  # how Claude Code returns the --json-schema report
        return None
    return f"Tool {tool} is not allowed."
