"""Settings and the prompt. In the cluster both come from a ConfigMap, mounted at OPS_AGENT_CONFIG."""
import os
import tomllib
from pathlib import Path

DIR = Path(os.environ.get("OPS_AGENT_CONFIG", Path(__file__).resolve().parent.parent / "config"))


def load() -> dict:
    return tomllib.loads((DIR / "config.toml").read_text("utf-8"))
