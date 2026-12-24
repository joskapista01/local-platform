"""Polls Alertmanager and starts one Job per alert. Knows no tokens and never sees model output.

The Jobs are the ledger: their names, labels and ages answer "handled already?", "cooldown?" and "how many today?".
So the dispatcher keeps no state, and a restart cannot start a second run for the same alert. Finished Jobs stay for 25
hours (ttlSecondsAfterFinished), longer than the day that the daily limit looks at.
"""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone

from . import config
from .alerts import Alertmanager
from .models import Alert
from .shell import run


def job_name(alert: Alert) -> str:
    return "run-" + hashlib.sha256(f"{alert.fingerprint}/{alert.starts_at}".encode()).hexdigest()[:12]


def blocked_by(alert: Alert, jobs: list[dict], limits: dict, now: datetime) -> str | None:
    def age(job):
        return now - datetime.fromisoformat(job["metadata"]["creationTimestamp"])

    def finished(job):
        return any(c["type"] in ("Complete", "Failed") and c["status"] == "True"
                   for c in job.get("status", {}).get("conditions", []))

    if any(j["metadata"]["name"] == job_name(alert) for j in jobs):
        return "already handled"
    if not all(finished(j) for j in jobs):
        return "another run is active"
    if any(j["metadata"]["labels"].get("fingerprint") == alert.fingerprint
           and age(j) < timedelta(minutes=limits["cooldown_minutes"]) for j in jobs):
        return "cooldown"
    if sum(age(j) < timedelta(days=1) for j in jobs) >= limits["max_runs_per_day"]:
        return "daily limit"
    return None


def job(alert: Alert, cronjob: dict) -> dict:
    """A Job from the suspended CronJob `run`. Its pod spec stays exactly as it is in Git, and an admission policy
    enforces that. The alert travels as an annotation, which the pod reads as an environment variable."""
    if not re.fullmatch(r"[0-9a-f]{1,63}", alert.fingerprint):
        raise ValueError(f"unexpected fingerprint {alert.fingerprint!r}")
    template = json.loads(json.dumps(cronjob["spec"]["jobTemplate"]))
    template["spec"]["template"].setdefault("metadata", {})["annotations"] = {"alert": json.dumps(vars(alert))[:16000]}
    return {"apiVersion": "batch/v1", "kind": "Job", "spec": template["spec"],
            "metadata": {"name": job_name(alert), "labels": {"app": "ops-agent-run", "fingerprint": alert.fingerprint}}}


def main() -> None:
    cfg = config.load()
    source = Alertmanager(cfg["alerts"]["url"], cfg["alerts"]["match"])
    said = {}
    print(f"watching {cfg['alerts']['url']}, investigator: {cfg['investigator']['kind']}", flush=True)
    while True:
        try:
            for alert in source.firing():
                jobs = json.loads(run("kubectl", "get", "jobs", "-l", "app=ops-agent-run", "-o", "json"))["items"]
                state = blocked_by(alert, jobs, cfg["limits"], datetime.now(timezone.utc))
                if not state:
                    cronjob = json.loads(run("kubectl", "get", "cronjob", "run", "-o", "json"))
                    run("kubectl", "create", "-f", "-", stdin=json.dumps(job(alert, cronjob)))
                    state = "started " + job_name(alert)
                if said.get(alert.fingerprint) != state:
                    print(f"{alert.name}: {state}", flush=True)
                said[alert.fingerprint] = state
        except (OSError, RuntimeError, ValueError) as err:
            print(f"poll failed, trying again: {err}", flush=True)
        time.sleep(cfg["alerts"]["poll_seconds"])


if __name__ == "__main__":
    main()
