"""Checks the agent's change by what it does to the rendered manifests, not by what the agent says about it."""
import json
from fnmatch import fnmatchcase
from pathlib import Path

from .shell import run


class GateError(Exception):
    pass


def flatten(value, path="") -> dict:
    """{'spec.template...containers.shop-api.image': 'python:3.13', ...}. Named list items are keyed by name."""
    if isinstance(value, dict) and value:
        items = value.items()
    elif isinstance(value, list) and value:
        names = [v.get("name") if isinstance(v, dict) else None for v in value]
        unique = all(names) and len(set(names)) == len(names)
        items = zip(names if unique else range(len(value)), value)
    else:
        return {path: value}
    out = {}
    for key, child in items:
        out |= flatten(child, f"{path}.{key}" if path else str(key))
    return out


def changed_fields(before: list[dict], after: list[dict]) -> list[str]:
    def index(objects):
        return {f"{o['kind']}/{o['metadata']['name']}/{path}": value
                for o in objects for path, value in flatten(o).items()}
    old, new = index(before), index(after)
    missing = object()
    return sorted(k for k in old.keys() | new.keys() if old.get(k, missing) != new.get(k, missing))


def render(app: Path) -> list[dict]:
    """The rendered objects as JSON. `label --local` is the way to get JSON from kubectl without a cluster."""
    text = run("kubectl", "label", "--local", "-f", "-", "-o", "json", "ops-agent/gate=1",
               stdin=run("kubectl", "kustomize", app))
    decoder, objects, position = json.JSONDecoder(), [], 0
    while position < len(text.rstrip()):
        obj, position = decoder.raw_decode(text, position)
        objects += obj["items"] if obj["kind"] == "List" else [obj]
        while position < len(text) and text[position].isspace():
            position += 1
    return objects


def check(workdir: Path, base: Path, limits: dict) -> list[str]:
    """Returns the manifest fields that change. Raises GateError if the change is out of bounds."""
    git = lambda *a: run("git", "-C", workdir, *a)  # noqa: E731
    git("add", "--all")
    raw = [line.split(maxsplit=5) for line in git("diff", "--cached", "--raw", "--no-renames").splitlines()]
    if not raw:
        raise GateError("the report says fix, but no file changed")
    for old_mode, new_mode, _, _, status, path in raw:
        if status != "M" or old_mode.lstrip(":") != new_mode or not path.startswith("apps/"):
            raise GateError(f"only edits to existing files under apps/ are allowed, got {status} {path}")
    if len(raw) > limits["max_files"]:
        raise GateError(f"{len(raw)} files changed, the limit is {limits['max_files']}")
    stats = [line.split("\t")[:2] for line in git("diff", "--cached", "--numstat").splitlines()]
    if any("-" in s for s in stats) or sum(int(n) for s in stats for n in s) > limits["max_changed_lines"]:
        raise GateError(f"more than {limits['max_changed_lines']} changed lines")

    fields = []
    for app in sorted({"/".join(line[5].split("/")[:2]) for line in raw}):
        try:
            fields += changed_fields(render(base / app), render(workdir / app))
        except RuntimeError as err:
            raise GateError(f"the manifests no longer render: {err}") from None
    refused = [f for f in fields if not any(fnmatchcase(f, p) for p in limits["allowed_fields"])]
    if refused:
        raise GateError(f"fields outside the allowlist changed: {', '.join(refused)}")
    if not fields:
        raise GateError("the edit changes nothing in the rendered manifests")
    return fields
