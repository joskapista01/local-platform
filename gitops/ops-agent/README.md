# ops-agent

An alert starts Claude Code with read-only access to the app's namespace. It finds the cause and proposes a manifest fix
as a pull request in [ops-agent-test-app](https://github.com/joskapista01/ops-agent-test-app). You merge, Argo CD deploys.

```mermaid
flowchart LR
  am[Alertmanager] -- polled --> d[dispatcher]
  d -- one Job per alert --> i
  subgraph job[Job, copied from CronJob run]
    i["investigate: Claude Code<br/>Claude token, read access"] -- patch and report --> p["publish: gate, then push<br/>GitHub token"]
  end
  p --> pr[Pull request]
```

There is no image to build. The code in `opsagent/` is mounted from a ConfigMap into the stock Python image. Claude Code
and kubectl are downloaded once, as published, and checked against the checksums in `opsagent/tools.py`.

## Setup

The agent needs two tokens. They are never in Git. External Secrets Operator copies them from 1Password, see
[Secrets](../../README.md#secrets). Without them runs fail, but everything else works. Create them once:

**1. Claude**, on your own subscription. `claude setup-token` prints a token that is valid for one year. Runs use the
same plan limits as your own work.

**2. GitHub.** Create a [fine-grained token](https://github.com/settings/personal-access-tokens/new) for the repository
`ops-agent-test-app` only, with **Contents** and **Pull requests** set to read and write, and nothing else. Without the
Workflows permission, GitHub refuses pushes that change CI.

Save both in the vault of the service account, in the field `credential`:

| 1Password item | Secret in the cluster |
|---|---|
| `Claude Code token` | `claude-token` |
| `Ops Agent GitHub Token` | `github-token` |

The names are set in [ops-agent-secrets](../ops-agent-secrets/onepassword.yaml). To replace a token, change it in 1Password.
`kubectl get externalsecret -n ops-agent` shows whether the last copy worked.

### Without 1Password

```bash
export KUBECONFIG=~/.kube/local-platform.yaml
for name in claude-token github-token; do
  read -rsp "$name: " t; echo
  kubectl create secret generic $name -n ops-agent --from-file=token=<(printf %s "$t")
done; unset t
```

To replace a token, delete its Secret and run the loop for it again. `./platform.sh down` deletes both.

## Use

```bash
kubectl logs -n ops-agent deploy/dispatcher -f          # alerts, and why one was skipped
kubectl get jobs -n ops-agent                           # runs of the last 25 hours
kubectl logs -n ops-agent job/<run> -c publish          # the outcome: proposed, escalated, skipped or failed
kubectl logs -n ops-agent job/<run> -c investigate      # every tool call and the transcript
```

Grafana shows the same for the last 7 days, with a link to each pull request: http://grafana.localhost.
An escalation is only in the log so far, nothing notifies you. To break the app on purpose, use lab 002 in ai-stack.
Settings are in `config/config.toml`. `max_runs_per_day = 0` pauses the agent, and `kind = "scripted"` tests the
pipeline without a model.
`history_commits` sets how many commits to `apps/` the agent sees. It is 0 here, because in the lab the last commit is
always the cause. The log and metric queries still reach back to earlier runs.
`runbook_server` turns on the search in runbooks and past incidents. It is empty here, which means off.

## Guardrails

| Risk | Control | Where |
|---|---|---|
| The model changes the cluster | Its identity can only get and list, only in namespaces that bind it. No Secrets, no exec. Checked before every run | `identity.yaml`, `opsagent/investigate.py` |
| The model runs other commands | A hook allows single kubectl get, describe and logs calls, and edits under `apps/`. If the hook crashes, the call is refused | `opsagent/policy.py`, `opsagent/hook.py` |
| The model queries other namespaces | The query server fixes the namespace to `shop`, caps range and size, and logs every query. The model has no network tools | [query-mcp](../query-mcp/README.md) |
| The model reads other teams' documents, or changes one | Off by default. The search server's database role can only select, and only `shop` and `shared` | [runbooks](../runbooks/README.md) |
| The model pushes code | The GitHub token is only in the second container, which checks the patch in a fresh clone first | `opsagent/publish.py` |
| A harmful fix | Only container `resources` and `env` may change, compared in the rendered manifests. You review the rest | `opsagent/gate.py` |
| The dispatcher starts something else | An admission policy accepts only the pod spec of the CronJob `run` in Git | `manifests/admission.yaml` |
| Data leaves the cluster | Runs reach only Anthropic, GitHub, DNS, the API server, and in this cluster the telemetry collector, the query server and the runbook search | `manifests/network.yaml` |
| Runaway cost | One run at a time, one per alert, 10 a day, 25 turns, none while a pull request for the alert is open | `config/config.toml` |

**Known limits:**

- The 1Password service account token is a Secret in this namespace too. No pod mounts it, and neither the model's identity
  nor the dispatcher can read it.
- Network rules work on addresses. If GitHub adds a range, runs fail until `manifests/network.yaml` has it. GitHub's
  ranges also cover other people's repositories.
- Pod logs and metrics of `shop` go to Anthropic as model input, and the root cause ends up in a public pull request. Lab data only.
- The audit record is the pod log. It is kept for 25 hours in the pod and for 7 days in Loki.
- x86-64 only.

## Model access

`auth = "subscription"` sends your token straight to Anthropic, from the unmodified CLI. With API keys, use
`auth = "gateway"`: put a gateway key in a Secret `gateway-key` (key `token`), set `base_url`, and allow the gateway in
`manifests/network.yaml`. The code never sends the subscription token to a gateway.

## Telemetry

Claude Code sends one OpenTelemetry event per model request, tool call and permission decision to Alloy, with tokens, cost,
duration and success, but no prompts, answers, commands or output. The run's own pod log does hold the transcript, and
Loki stores it like every pod log. If the collector is down, the run goes on without telemetry.
`telemetry = ""` in `config/config.toml` turns it off.

## Tests

`python3 -m pytest gitops/ops-agent` needs pytest, kubectl and git, but no cluster.

## Sources (checked 2026-12-24)

- Long-lived token: https://code.claude.com/docs/en/authentication
- Subscription sign-in is for your own use of the unmodified CLI: https://code.claude.com/docs/en/legal-and-compliance
- Hosts Claude Code needs: https://code.claude.com/docs/en/network-config
- Telemetry: https://code.claude.com/docs/en/monitoring-usage
- Anthropic addresses: https://platform.claude.com/docs/en/api/ip-addresses, GitHub addresses: https://api.github.com/meta
