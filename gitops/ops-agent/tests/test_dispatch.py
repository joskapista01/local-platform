from datetime import datetime, timedelta, timezone

import pytest

from opsagent.dispatch import blocked_by, job, job_name
from opsagent.models import Alert

NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)
ALERT = Alert("abc123", "2026-01-01T23:59:00Z", {"alertname": "X", "namespace": "shop"}, {})
LIMITS = {"cooldown_minutes": 5, "max_runs_per_day": 3}


def past(minutes, name="other", fingerprint="fff", done="Complete"):
    return {"metadata": {"name": name, "labels": {"fingerprint": fingerprint},
                         "creationTimestamp": (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")},
            "status": {"conditions": [{"type": done, "status": "True"}] if done else []}}


@pytest.mark.parametrize("jobs,reason", [
    ([], None),
    ([past(60), past(90)], None),
    ([past(60, name=job_name(ALERT))], "already handled"),
    ([past(1, done=None)], "another run is active"),
    ([past(4, fingerprint="abc123", done="Failed")], "cooldown"),
    ([past(6, fingerprint="abc123")], None),
    ([past(60), past(70), past(80)], "daily limit"),
    ([past(60), past(70), past(24 * 60 + 1)], None),
])
def test_limits(jobs, reason):
    assert blocked_by(ALERT, jobs, LIMITS, NOW) == reason


def test_job_keeps_the_pod_spec_and_carries_the_alert():
    pod = {"containers": [{"name": "publish"}]}
    cronjob = {"spec": {"jobTemplate": {"spec": {"backoffLimit": 0, "template": {"spec": pod}}}}}
    made = job(ALERT, cronjob)
    assert made["spec"]["template"]["spec"] == pod
    assert '"alertname": "X"' in made["spec"]["template"]["metadata"]["annotations"]["alert"]
    assert "annotations" not in cronjob["spec"]["jobTemplate"]["spec"]["template"].get("metadata", {})


def test_strange_fingerprint_is_refused():
    with pytest.raises(ValueError):
        job(Alert("../x", "", {}, {}), {})
