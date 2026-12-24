import json
import shutil
from pathlib import Path

import pytest

from opsagent import config, gate, publish
from opsagent.models import Alert
from opsagent.shell import run

ALERT = Alert("abc123", "t", {"alertname": "X", "container": "shop-api"}, {})
REPORT = {"action": "fix", "root_cause": "r", "evidence": [{"command": "c", "finding": "f"}], "confidence": "high",
          "change": "c", "risk": "r", "suspicious_content": ""}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """An app repo, and the /work folder as the investigate container leaves it after `edit`."""
    source, origin, clone, work = (tmp_path / n for n in ("source", "origin", "clone", "work"))
    shutil.copytree(Path(__file__).parent / "fixture", source)
    git = lambda repo, *a: run("git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", *a)  # noqa: E731
    run("git", "init", "-q", "-b", "main", source)
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "x")
    run("git", "clone", "-q", "--bare", source, origin)
    run("git", "clone", "-q", origin, clone)
    work.mkdir()
    (tmp_path / "scratch").mkdir()
    opened = []
    monkeypatch.setattr(publish, "open_pull_request", lambda app, token, *a: opened.append(a) or "URL")
    monkeypatch.setattr(publish, "authenticated", lambda url, token: None)
    cfg = config.load()
    cfg["app"]["url"] = str(origin)

    def go(old="192Mi", new="256Mi", **report):
        path = clone / "apps/shop/deployment.yaml"
        path.write_text(path.read_text().replace(old, new))
        (work / "fix.patch").write_text(git(clone, "diff"))
        base = git(clone, "rev-parse", "HEAD").strip()
        (work / "report.json").write_text(json.dumps({"base": base, "report": REPORT | report, "stats": {}}))
        return publish.publish(cfg, ALERT, "run-1", work, tmp_path / "scratch", "token")
    go.opened, go.origin, go.work, go.git, go.source = opened, origin, work, git, source
    return go


def test_a_fix_becomes_a_branch_and_a_pull_request(setup):
    assert setup() == "proposed: URL"
    assert setup.opened[0][:2] == ("agent/abc123-1", "Fix X for shop-api")
    assert "agent/abc123-1" in setup.git(setup.origin, "branch")


def test_a_refused_change_is_not_pushed(setup):
    with pytest.raises(gate.GateError, match="runAsUser"):
        setup("runAsUser: 65534", "runAsUser: 0")
    assert not setup.opened and "agent/" not in setup.git(setup.origin, "branch")


def test_escalation_pushes_nothing(setup):
    assert setup(action="escalate").startswith("escalated")
    assert not setup.opened


def test_stale_base_is_skipped(setup):
    setup.git(setup.source, "commit", "-q", "--allow-empty", "-m", "newer")
    setup.git(setup.source, "push", "-q", str(setup.origin), "main")
    assert setup().startswith("skipped: main moved")


def test_a_link_in_work_is_not_followed(setup, tmp_path):
    (setup.work / "report.json").symlink_to(tmp_path / "x")
    with pytest.raises(OSError):
        publish.read(setup.work / "report.json")


def test_model_text_is_cleaned():
    out = publish.clean("ask @bob, token=abc123, <img src=x> https://evil.example")
    assert "@bob" not in out and "abc123" not in out and "<img" not in out and "https://evil" not in out


def test_token_goes_to_one_host_only():
    env = publish.authenticated("https://github.com/a/b.git", "secret")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader" and "secret" not in str(env)
