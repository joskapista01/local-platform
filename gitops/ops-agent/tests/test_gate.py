import shutil
from pathlib import Path

import pytest

from opsagent import config, gate
from opsagent.shell import run

LIMITS = config.load()["gate"]
MANIFEST = "apps/shop/deployment.yaml"


def deployment(memory="64Mi", user=65534, env=None):
    container = {"name": "shop-api", "image": "python", "resources": {"limits": {"memory": memory}},
                 "securityContext": {"runAsUser": user}}
    if env:
        container["env"] = env
    return [{"kind": "Deployment", "metadata": {"name": "shop-api"},
             "spec": {"template": {"spec": {"containers": [container]}}}}]


@pytest.fixture
def repos(tmp_path):
    base, work = tmp_path / "base", tmp_path / "work"
    shutil.copytree(Path(__file__).parent / "fixture", base)
    run("git", "init", "-q", "-b", "main", base)
    run("git", "-C", base, "add", "-A")
    run("git", "-C", base, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    run("git", "clone", "-q", base, work)
    return base, work


def edit(work, old="192Mi", new="256Mi", name=MANIFEST):
    path = work / name
    path.write_text(path.read_text().replace(old, new))


def check(monkeypatch, repos, before, after):
    base, work = repos
    monkeypatch.setattr(gate, "render", lambda app: before if app.is_relative_to(base) else after)
    return gate.check(work, base, LIMITS)


def test_memory_change_passes(monkeypatch, repos):
    edit(repos[1])
    fields = check(monkeypatch, repos, deployment(), deployment("192Mi"))
    assert fields == ["Deployment/shop-api/spec.template.spec.containers.shop-api.resources.limits.memory"]


def test_new_env_passes(monkeypatch, repos):
    edit(repos[1])
    assert check(monkeypatch, repos, deployment(), deployment(env=[{"name": "A", "value": "1"}]))


def test_run_as_root_is_refused_even_next_to_a_valid_fix(monkeypatch, repos):
    edit(repos[1])
    with pytest.raises(gate.GateError, match="runAsUser"):
        check(monkeypatch, repos, deployment(), deployment("192Mi", user=0))


def test_new_object_is_refused(monkeypatch, repos):
    edit(repos[1])
    extra = [{"kind": "ClusterRoleBinding", "metadata": {"name": "x"}, "subjects": []}]
    with pytest.raises(gate.GateError, match="ClusterRoleBinding"):
        check(monkeypatch, repos, deployment(), deployment() + extra)


@pytest.mark.parametrize("damage,message", [
    (lambda w: None, "no file changed"),
    (lambda w: (w / "apps/shop/new.yaml").write_text("x"), "existing files"),
    (lambda w: (w / MANIFEST).unlink(), "existing files"),
    (lambda w: (w / "README.md").write_text("x"), "existing files"),
    (lambda w: (w / MANIFEST).write_text("a: 1\n" * 50), "changed lines"),
])
def test_file_rules(monkeypatch, repos, damage, message):
    damage(repos[1])
    with pytest.raises(gate.GateError, match=message):
        check(monkeypatch, repos, deployment(), deployment("192Mi"))



def test_render_needs_no_cluster(repos):
    edit(repos[1], "memory: 192Mi", "memory: 256Mi")
    assert gate.check(repos[1], repos[0], LIMITS) == [
        "Deployment/shop-api/spec.template.spec.containers.shop-api.resources.limits.memory"]


def test_image_change_is_refused(repos):
    edit(repos[1], "ops-agent-test-app #", "evil #")
    with pytest.raises(gate.GateError, match="image"):
        gate.check(repos[1], repos[0], LIMITS)
