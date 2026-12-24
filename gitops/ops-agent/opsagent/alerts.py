"""AlertSource implementations. Polling instead of a webhook: no listener, no firewall rule, no caller to authenticate."""
import json
import urllib.request

from .models import Alert


class Alertmanager:
    def __init__(self, base_url: str, match: dict):
        self.url = f"{base_url}/api/v2/alerts?active=true&silenced=false&inhibited=false"
        self.match = match
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # in the cluster, never via a proxy

    def firing(self) -> list[Alert]:
        with self.http.open(self.url, timeout=5) as response:
            alerts = json.load(response)
        return [Alert(a["fingerprint"], a["startsAt"], a["labels"], a["annotations"]) for a in alerts
                if all(a["labels"].get(k) == v for k, v in self.match.items())]

