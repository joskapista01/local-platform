"""Second container of a run: checks the patch in a fresh clone, then opens the pull request.

It holds the GitHub token, so it treats everything in /work as untrusted: the model wrote it.
"""
import base64
import json
import os
import re
import urllib.request
from pathlib import Path

from . import config, gate
from .models import Alert
from .shell import run

SECRETS = re.compile(r"(gh[pousr]_\w{20,}|github_pat_\w+|sk-[\w-]{20,}|AKIA\w{16}|eyJ[\w-]+\.[\w-]+\.[\w-]+"
                     r"|(?i:password|secret|token|api[_-]?key)\s*[=:]\s*\S+)")
MAX_BYTES = 1_000_000


def clean(text) -> str:
    """Model output goes into a public pull request: drop likely secrets, mentions, HTML and links."""
    text = SECRETS.sub("[redacted]", str(text)).replace("@", "@\u200b").replace("<", "&lt;")
    return text.replace("://", ":\u200b//")[:4000]


def read(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)  # a link could point at this container's own files
    with os.fdopen(fd, encoding="utf-8") as f:
        text = f.read(MAX_BYTES + 1)
    if len(text) > MAX_BYTES:
        raise gate.GateError(f"{path.name} is too big")
    return text


def pr_body(alert: Alert, report: dict, fields: list[str], stats: dict, run_id: str) -> str:
    evidence = "\n".join(f"- `{clean(e['command']).replace('`', '')}`: {clean(e['finding'])}"
                         for e in report["evidence"][:20])
    warning = f"\n## Suspicious content\n{clean(report['suspicious_content'])}\n" if report["suspicious_content"] else ""
    return f"""Proposed by the ops agent for alert `{clean(alert.name)}`. Nothing was changed in the cluster.

## Root cause ({clean(report['confidence'])} confidence)
{clean(report['root_cause'])}

## Evidence
{evidence}

## Change
{clean(report['change'])}

Fields that change in the rendered manifests (computed, not written by the agent):
{chr(10).join(f'- `{clean(f)}`' for f in fields)}

## Risk and rollback
{clean(report['risk'])}
{warning}
---
Run `{run_id}`, {clean(json.dumps(stats))}. Transcript: `kubectl logs -n ops-agent job/{run_id} -c investigate`, kept for about a day.
"""


def authenticated(url: str, token: str) -> dict:
    """Git settings that send the token to this host only. In the environment, so it is in no command line or file."""
    host = re.match(r"https?://[^/]+/", url).group()
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return os.environ | {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{host}.extraheader",
                         "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}


def open_pull_request(app: dict, token: str, branch: str, title: str, body: str) -> str:
    request = urllib.request.Request(
        f"{app['api']}/repos/{app['repo']}/pulls", method="POST",
        data=json.dumps({"title": title, "head": branch, "base": "main", "body": body}).encode(),
        headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["html_url"]


def publish(cfg: dict, alert: Alert, run_id: str, work: Path, scratch: Path, token: str) -> str:
    result = json.loads(read(work / "report.json"))
    if "skip" in result:
        return f"skipped: {result['skip']}"
    report, app = result["report"], cfg["app"]
    if report["action"] != "fix":
        return f"escalated: {report['root_cause']} Next: {report['change']}"

    base, repo = scratch / "base", scratch / "repo"
    for clone in (base, repo):
        run("git", "clone", "-q", "--depth", "10", "--branch", "main", app["url"], clone)
    if run("git", "-C", repo, "rev-parse", "HEAD").strip() != result["base"]:
        return "skipped: main moved during the investigation, the next alert starts a new run"
    patch = scratch / "fix.patch"
    patch.write_text(read(work / "fix.patch"), "utf-8", newline="\n")
    if not patch.stat().st_size:
        raise gate.GateError("the report says fix, but no file changed")
    run("git", "-C", repo, "apply", "--index", patch)
    fields = gate.check(repo, base, cfg["gate"])

    branch = f"agent/{alert.fingerprint}-{run_id.removeprefix('run-')}"
    title = f"Fix {clean(alert.name)} for {clean(alert.labels.get('container', app['namespace']))}"
    git = lambda *a, **kw: run("git", "-C", repo, *a, **kw)  # noqa: E731
    git("switch", "-q", "-c", branch)
    git("-c", "user.name=ops-agent", "-c", "user.email=ops-agent@localhost", "commit", "-q", "-m", title)
    git("push", "-q", "origin", branch, env=authenticated(app["url"], token))
    body = pr_body(alert, report, fields, result["stats"], run_id)
    return "proposed: " + open_pull_request(app, token, branch, title, body)


def main() -> None:
    alert = Alert(**json.loads(os.environ["ALERT"]))
    try:
        outcome, code = publish(config.load(), alert, os.environ["RUN_ID"], Path("/work"), Path("/tmp"),
                                os.environ["GITHUB_TOKEN"]), 0
    except gate.GateError as err:
        outcome, code = f"escalated: the change was refused, {err}", 0
    except (RuntimeError, OSError, ValueError, KeyError, TypeError) as err:
        outcome, code = f"failed: {type(err).__name__}: {err}", 1
    print(outcome, flush=True)
    Path("/dev/termination-log").write_text(outcome[:4000], "utf-8")  # shows in kubectl describe pod
    raise SystemExit(code)


if __name__ == "__main__":
    main()
