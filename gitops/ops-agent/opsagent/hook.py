"""Claude Code PreToolUse hook: applies policy.py to every tool call and writes the audit line first.

The run has no allow rules, so a call goes through only when this hook says so. If the hook crashes or times out,
`onFailure: block` and the dontAsk mode both refuse the call.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import policy  # noqa: E402

workdir, audit = Path(sys.argv[1]), Path(sys.argv[2])
event = json.loads(sys.stdin.buffer.read())
tool, tool_input = event["tool_name"], event["tool_input"]
reason = policy.check(tool, tool_input, workdir)
decision = "deny" if reason else "allow"

with audit.open("a", encoding="utf-8") as log:
    log.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "decision": decision,
                          "reason": reason, "tool": tool, "input": tool_input}) + "\n")

print(json.dumps({"hookSpecificOutput": {
    "hookEventName": "PreToolUse", "permissionDecision": decision,
    "permissionDecisionReason": reason or "Allowed by the lab policy"}}))
