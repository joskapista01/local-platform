"""First container of a run: the model, with read access to one namespace and no GitHub token.

Leaves report.json and fix.patch in /work for the publish container.
"""
import json
import os
import string
import sys
import urllib.request
from pathlib import Path

from . import config, investigators
from .models import Alert, InvestigatorError, Task
from .shell import run

ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
MUST_ALLOW = [("list", "pods"), ("get", "pods/log"), ("list", "events"), ("list", "deployments.apps")]
MUST_REFUSE = [("get", "secrets"), ("create", "pods/exec"), ("create", "pods"), ("delete", "pods"),
               ("patch", "deployments.apps"), ("create", "pods/portforward")]
MUST_REFUSE_ELSEWHERE = [("ops-agent", "get", "secrets"), ("ops-agent", "create", "jobs.batch"),
                         ("argocd", "get", "secrets"), ("argocd", "patch", "applications.argoproj.io"),
                         ("argocd", "list", "pods"), ("monitoring", "list", "pods")]


def write_kubeconfig(path: Path, namespace: str) -> None:
    host, port = os.environ["KUBERNETES_SERVICE_HOST"], os.environ["KUBERNETES_SERVICE_PORT"]
    path.write_text(json.dumps({
        "apiVersion": "v1", "kind": "Config", "current-context": "agent",
        "clusters": [{"name": "local", "cluster": {"server": f"https://{host}:{port}",
                                                   "certificate-authority": str(ACCOUNT / "ca.crt")}}],
        "users": [{"name": "agent", "user": {"tokenFile": str(ACCOUNT / "token")}}],
        "contexts": [{"name": "agent", "context": {"cluster": "local", "user": "agent", "namespace": namespace}}]}))


def rbac_problems(kubeconfig: Path, namespace: str) -> list[str]:
    """Ask the API server what this identity can do, instead of trusting the YAML."""
    def can(verb, resource, where=namespace):
        answer = run("kubectl", "--kubeconfig", kubeconfig, "auth", "can-i", verb, resource, "-n", where,
                     check=False).strip()
        if answer not in ("yes", "no"):
            raise RuntimeError("the API server does not answer, cannot check permissions")
        return answer == "yes"
    return ([f"agent cannot {v} {r}" for v, r in MUST_ALLOW if not can(v, r)]
            + [f"agent CAN {v} {r}" for v, r in MUST_REFUSE if can(v, r)]
            + [f"agent CAN {v} {r} in {ns}" for ns, v, r in MUST_REFUSE_ELSEWHERE if can(v, r, ns)])


def open_proposal(app: dict, fingerprint: str) -> str | None:
    """An open pull request for the same alert. Checked before the model runs, so waiting for a review costs nothing."""
    request = urllib.request.Request(f"{app['api']}/repos/{app['repo']}/pulls?state=open&per_page=100",
                                     headers={"Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            pulls = json.load(response)
    except OSError as err:
        print(f"cannot list open pull requests, going on: {err}", flush=True)
        return None
    return next((p["html_url"] for p in pulls if p["head"]["ref"].startswith(f"agent/{fingerprint}-")), None)


def clone(url: str, repo: Path, git_dir: Path):
    """Clone main and move its .git away from the agent. Returns git for this clone.

    Claude Code adds the last commit titles to the context by itself when it starts in a Git repository.
    """
    run("git", "clone", "-q", "--depth", "10", "--branch", "main", url, repo)
    (repo / ".git").rename(git_dir)
    return lambda *a: run("git", "-C", repo, f"--git-dir={git_dir}", "--work-tree=.", *a)


def prompt(alert: Alert, namespace: str, git, commits: int, runbooks: bool = False) -> str:
    untrusted = lambda text: text.replace("</untrusted", "&lt;/untrusted")  # noqa: E731
    history = "The Git history is not available in this run."
    if commits:
        log = git("log", f"-{commits}", "--format=commit %h %an %aI%n%s", "--patch", "--", "apps")[:12000]
        history = ("Last changes to `apps/`, newest first:\n"
                   f'<untrusted source="git log">\n{untrusted(log)}\n</untrusted>')
    tools = rules = ""
    if runbooks:
        tools, rules = (config.DIR / "runbooks.md").read_text("utf-8").split("---\n")
    return string.Template((config.DIR / "investigate.md").read_text("utf-8")).substitute(
        namespace=namespace, runbook_tools=tools, runbook_rules=rules,
        alert=untrusted(json.dumps({"labels": alert.labels, "annotations": alert.annotations,
                                    "startsAt": alert.starts_at}, indent=2)),
        files=git("ls-tree", "-r", "--name-only", "HEAD"),
        history=history)


def main() -> None:
    cfg, work = config.load(), Path("/work")
    alert = Alert(**json.loads(os.environ["ALERT"]))
    namespace = cfg["app"]["namespace"]

    def finish(**report) -> None:
        (work / "report.json").write_text(json.dumps(report), "utf-8")

    if url := open_proposal(cfg["app"], alert.fingerprint):
        return finish(skip=f"waiting for review of {url}")
    kubeconfig, repo, audit = work / "kubeconfig", work / "repo", work / "audit"
    audit.mkdir()
    write_kubeconfig(kubeconfig, namespace)
    if problems := rbac_problems(kubeconfig, namespace):
        sys.exit(f"refusing to start, permissions are wrong: {'; '.join(problems)}")
    git = clone(cfg["app"]["url"], repo, work / "git")
    base = git("rev-parse", "HEAD").strip()
    options = cfg["investigator"]
    text = prompt(alert, namespace, git, options["history_commits"], bool(options.get("runbook_server")))
    task = Task(text, repo, kubeconfig, audit, namespace)
    try:
        result = investigators.build(cfg).investigate(task)
    except InvestigatorError as err:
        sys.exit(f"investigation failed: {err}")
    finally:
        for name in ("tools.jsonl", "transcript.jsonl", "stderr.log"):  # the pod log is the audit record
            if (audit / name).exists():
                print(f"--- {name}\n{(audit / name).read_text('utf-8', errors='replace')}", flush=True)
    git("add", "--all")
    (work / "fix.patch").write_text(git("diff", "--cached", "--binary", base), "utf-8", newline="\n")
    finish(base=base, report=result.report, stats=result.stats)


if __name__ == "__main__":
    main()
