import json
import subprocess
import sys
from pathlib import Path

import pytest

from opsagent import policy

ROOT = Path(__file__).resolve().parent.parent

ALLOWED = [
    "kubectl get pods -n shop",
    "kubectl get pods -nshop -oyaml",
    "kubectl describe pod shop-api-1 -n shop",
    "kubectl logs deploy/shop-api -n shop --previous --tail=50",
    "kubectl logs shop-api-1 --tail 50 -c shop-api",
    "kubectl get pods -o jsonpath='{.items[*].status.phase}'",
    'kubectl get events -n shop --field-selector "type!=Normal"'.replace("!", "="),
]
REFUSED = [
    "kubectl delete pod x -n shop",
    "kubectl exec x -- env",
    "kubectl -n shop delete pod x",
    "kubectl get pods --kubeconfig /home/me/.kube/config",
    "kubectl get pods --kubeconfig=/home/me/.kube/config",
    "kubectl get pods --context prod",
    "kubectl get pods -s https://evil.example",
    "kubectl get pods --token abc",
    "kubectl get pods --as admin",
    "kubectl get -f /etc/passwd",
    "kubectl get --raw /api",
    "kubectl logs x -f",
    "kubectl logs x -pf",
    "kubectl get pods -w",
    "kubectl get pods -o go-template-file=/etc/passwd",
    "kubectl get pods -o jsonpath-file=/etc/passwd",
    "kubectl get pods -o",
    "kubectl get pods; rm -rf /",
    "kubectl get pods && id",
    "kubectl get pods | sh",
    "kubectl get pods > apps/shop/x",
    "kubectl get pods & id",
    "kubectl get pods\nid",
    "kubectl get $(id)",
    "kubectl get `id`",
    'kubectl get "$(id)"',
    "kubectl get pods 'x",
    "FOO=1 kubectl get pods",
    "/tmp/kubectl get pods",
    "cat /etc/passwd",
    "ls",
    "",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_allowed(command):
    assert policy.check_kubectl(command) is None


@pytest.mark.parametrize("command", REFUSED)
def test_refused(command):
    assert policy.check_kubectl(command)


@pytest.fixture
def work(tmp_path):
    root = tmp_path / "work"
    (root / "apps/shop").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".git/config").write_text("x")
    (root / "apps/shop/deployment.yaml").write_text("x")
    (tmp_path / "admin.kubeconfig").write_text("secret")
    (root / "apps/link").symlink_to(tmp_path)
    return root


@pytest.mark.parametrize("tool,path,ok", [
    ("Read", "apps/shop/deployment.yaml", True),
    ("Read", "../admin.kubeconfig", False),
    ("Read", "apps/link/admin.kubeconfig", False),
    ("Read", ".git/config", False),
    ("Read", "/etc/passwd", False),
    ("Edit", "apps/shop/deployment.yaml", True),
    ("Edit", "apps/shop/new.yaml", False),
    ("Edit", "apps/link/admin.kubeconfig", False),
    ("Edit", "README.md", False),
    ("Write", "apps/shop/deployment.yaml", False),
    ("WebFetch", "x", False),
    ("mcp__query__search_logs", "x", True),
    ("mcp__query__delete_logs", "x", False),
    ("mcp__runbooks__search_runbooks", "x", True),
    ("mcp__runbooks__read_runbook", "x", True),
    ("mcp__runbooks__write_runbook", "x", False),
    ("mcp__other__search_logs", "x", False),
])
def test_files(work, tool, path, ok):
    assert (policy.check(tool, {"file_path": path}, work) is None) is ok
    absolute = str(work / path) if not path.startswith("/") else path
    assert (policy.check(tool, {"file_path": absolute}, work) is None) is ok


def test_hook_decides_and_audits(work, tmp_path):
    def call(command):
        event = {"tool_name": "Bash", "tool_input": {"command": command}}
        done = subprocess.run([sys.executable, "-I", ROOT / "opsagent/hook.py", work, tmp_path / "audit.jsonl"],
                              input=json.dumps(event), capture_output=True, text=True, check=True)
        return json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"]
    assert call("kubectl get pods") == "allow"
    assert call("kubectl delete pod x") == "deny"
    lines = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [x["decision"] for x in lines] == ["allow", "deny"]
