# local-platform

One general-purpose local Kubernetes cluster (k3d), with Argo CD, defined as code. Each project gets its own namespace
and permissions on it. Labs that break the cluster itself should use a throwaway k3d cluster instead.

```mermaid
flowchart LR
  you[You] -- merge --> platform[local-platform repo]
  you -- merge --> app[ops-agent-test-app repo]
  subgraph k3d["k3d cluster 'local'"]
    argo[Argo CD] --> mon[monitoring: Prometheus, Alertmanager]
    argo --> logs[logs: Alloy, Loki]
    argo --> grafana[Grafana]
    argo --> query[query-mcp]
    argo --> shop[shop: the test app]
    argo --> agent[ops-agent: Claude Code]
    shop --> mon
    mon -- alerts, polled --> agent
    agent -- read-only --> shop
    agent -- telemetry --> logs
    agent -- queries --> query
    query -- shop only --> logs & mon
    logs --> grafana
    mon --> grafana
  end
  agent -- fix as pull request --> app
  platform -- polled every minute --> argo
  app -- polled every minute --> argo
```

Argo CD pulls from GitHub, so nothing outside the laptop needs access to the cluster. No credentials are stored here:
both repos are public. The ops agent's two tokens come from [1Password](#secrets).

## Setup

You need Docker, [k3d](https://k3d.io), kubectl and git. On Windows, run this in WSL 2 with Docker Desktop.

```
./platform.sh up
```

| What | Where |
|---|---|
| Grafana: logs, errors, alerts, agent runs | http://grafana.localhost, login from `./platform.sh grafana` |
| Argo CD | http://127.0.0.1:18080, login from `./platform.sh argocd` |
| Prometheus | http://127.0.0.1:19090 |
| Alertmanager | http://127.0.0.1:19093 |
| Admin kubeconfig | `~/.kube/local-platform.yaml`; `~/.kube/config` is never changed |

All ports bind to 127.0.0.1. Grafana needs port 80; if that is taken on your machine, change it in `install/k3d.yaml` and
add the port to the address. 19090 and 19093 are the ports the old Lab 002 cluster used, so delete that one first
(`k3d cluster delete ops-lab`).

`up` installs the cluster and Argo CD, nothing else. Argo CD then installs everything in `gitops/`; follow it with
`./platform.sh status`. Run `up` again after a reboot. `stop` pauses the cluster, `down` deletes it, and everything in Git
comes back with `up`. Logs and the Grafana password are not in Git, so `down` deletes them.

### Secrets

External Secrets Operator (ESO) copies the ops agent's tokens from 1Password into the cluster. Git holds only the names of
the vault and the items, in `gitops/ops-agent-secrets/`. ESO signs in with a 1Password service account that can read that
one vault and nothing else.

`up` puts the service account's token into the cluster. It reads the token with the 1Password CLI, so 1Password asks you to
approve once per new cluster. The token is never written to a file on your machine.

An approval covers every vault you can open, not only this token, and stays valid until the CLI was idle for
[10 minutes](https://www.1password.dev/cli/app-integration-security). So the script signs `op` out right after the read,
also when the read fails. Locking the 1Password app ends an approval too.

1. Install the [1Password CLI](https://www.1password.dev/cli/get-started) and turn on **Settings > Developer > Integrate
   with 1Password CLI** in the app. For WSL, install the CLI on Windows, because that one can
   ask the Windows app to unlock: `winget install 1password-cli` in a normal PowerShell, not as administrator. If WSL does
   not see the Windows PATH, link it once. The script takes `op` first, then `op.exe`, so either name works for the link:

   ```bash
   mkdir -p ~/.local/bin
   ln -sf "$(ls /mnt/c/Users/*/AppData/Local/Microsoft/WinGet/Packages/AgileBits.1Password.CLI*/op.exe | head -1)" ~/.local/bin/op
   op vault list   # 1Password asks you to approve
   ```

2. The script reads `op://Personal/ai-lab-service-account/credential`. For another place, set `LOCAL_PLATFORM_OP_REF`.

| When | Do |
|---|---|
| You change a token in 1Password | Nothing. The cluster has it within an hour. At once: `kubectl annotate externalsecret -n ops-agent --all force-sync=$(date +%s) --overwrite` |
| The service account expires, or you replace it | Save the new token in the same item, then `./platform.sh token` |
| `op` is missing or refuses | `up` goes on without it. Fix it and run `./platform.sh token`, or [create the two tokens by hand](gitops/ops-agent/README.md#without-1password) |

Without the 1Password token the Argo CD app `ops-agent-secrets` is `Degraded`, and everything else works. If you created the
tokens by hand before, ESO takes them over and replaces their values.

### Upgrade

k3d cannot add a port to an existing cluster. A cluster from before Grafana was added has to be created again:
`./platform.sh down`, `./platform.sh up`, and `up` reads the ops agent's tokens from 1Password again.
Until then everything else keeps working, the Argo CD app `grafana` stays `Progressing`, and you reach Grafana with
`kubectl port-forward -n grafana svc/grafana 3000:80` at http://localhost:3000.

## Logs and errors

Grafana opens on the dashboard of ops-agent-test-app: firing alerts, app containers, error lines, Argo CD state, and each
agent run with its outcome and pull request. **Namespace** and **Search in logs** filter the log panels. For free
queries use Explore, for example `{namespace="shop"} |= "cache"`.

- **Alloy** reads the logs of every pod from the node's files, plus the cluster events, and receives the ops agent's
  telemetry. **Loki** keeps all of it for 7 days.
- An out-of-memory kill writes no log line. It shows under *App containers* and as an alert.
- To change the dashboard, edit it in Grafana, export the JSON to `gitops/grafana/dashboards/` and open a PR. Changes in
  the browser cannot be saved. For another project, add a file and list it in `gitops/grafana/kustomization.yaml`.
- In the terminal, `k9s` and `stern -n ops-agent .` show the same pods live.

## Layout

| Folder | Content |
|---|---|
| `install/` | What the script applies: k3d config, Argo CD pinned by commit, and the root Application |
| `gitops/apps/` | The app of apps: one file per app, listed in `kustomization.yaml` |
| `gitops/<app>/` | The manifests of one app |

**Where an app lives:** if it needs no build, its manifests live here. If it has its own code and image, it gets its own
repo with its manifests, as `ops-agent-test-app` does. Then this repo holds only its Application and what the platform
grants it: namespace, quota, network policy and access.

## Add an app

1. Put the manifests in `gitops/<app>/`. For an app with its own repo, copy `gitops/ops-agent-test-app/` instead.
2. Add `gitops/apps/<app>.yaml` and list it in `gitops/apps/kustomization.yaml`. Copy `monitoring.yaml`, or
   `ops-agent-test-app.yaml` for an app with its own repo.
3. Open a PR. To try it first: `./platform.sh up --revision <branch>`. After the merge, `./platform.sh up` goes back to `main`.

To let the ops agent investigate a namespace, give it the label `ops-agent: investigate` (its alerts start the agent) and
an `access.yaml` (the agent can read it).

## Guardrails

- **An app repo cannot widen its own rights.** Its Argo CD project allows only Deployments, Services and ConfigMaps in its
  own namespace. Permissions, quotas and network policies are changed here.
- **The built-in Argo CD project is emptied**, so an Application that names no project deploys nothing.
- **Workloads are boxed in:** restricted Pod Security, a memory and CPU quota, traffic only inside the namespace plus DNS.
- **Logs are readable only through Grafana's login.** Loki accepts connections only from Alloy, Grafana and
  the query server of the ops agent, which is limited to `shop`. Alloy runs as root without capabilities, with a read-only view of the pod log folder, because those files belong to root.
- **ESO sees one namespace.** It can read and write Secrets in `ops-agent` only, not in the rest of the cluster, and its
  Argo CD project refuses a chart that asks for more. Whoever can read Secrets in `ops-agent` can read the whole 1Password
  vault, so keep nothing else in that vault.
- **The ops agent only reads:** pods, logs, events, services, config maps and deployments, only in namespaces that bind it.
  No Secrets, no exec. Logs and metrics over time come from [query-mcp](gitops/query-mcp/README.md).

**Merging to `main` in this repo is cluster admin on your laptop's cluster.** Protect `main`. Also, anything on the
laptop can open Prometheus and Alertmanager, which have no login.

## Tests

`tests/static.sh` validates all manifests (needs shellcheck, kubeconform and pytest). `tests/e2e.sh` checks the guardrails and the
alert and log paths on the running cluster; it adds short-lived pods to `shop`, and one of them raises a real alert. The ops
agent ignores it, because it only handles the `shop-api` container. CI runs both on every PR, on a fresh cluster on a GitHub-hosted runner.

## Pull requests that change tests or CI

Nothing stops a coding agent from weakening a test to get a green result, so a change to tests or CI must be easy to see.
Such a pull request gets the label `⚠ touches-tests` and one comment that lists the files. The check
`tests-and-ci-explained` fails until the description explains each file, by path or by folder:

```
## Test and CI changes
- `tests/e2e.sh`: the port moved to 8081, the assertion is the same.
```

It covers `.github/`, every `tests/` folder, `test_*.py`, `conftest.py` and `pytest.ini`, so also itself. It sees that a
reason exists, not that it is true; that part is your review. Dependabot's own commits are flagged but need no reason.

The check is a [composite action](.github/actions/flag-test-changes/action.yaml) that other repos use too. Copy
[the workflow](.github/workflows/flag-test-changes.yaml), pin the action to a commit instead of `main`, and add other
check scripts with the input `paths`. It runs on `pull_request_target`, which takes the workflow from `main`: a pull
request cannot switch off its own check, and it works for forks. That event has a token that can write to pull requests, so the workflow must
never check out or run code from the pull request.

## Sources (checked 2026-12-24)

- App of apps: https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/
- Argo CD projects: https://argo-cd.readthedocs.io/en/stable/user-guide/projects/
- k3d config file: https://k3d.io/stable/usage/configfile/
- Loki OTLP endpoint: https://grafana.com/docs/loki/latest/send-data/otel/
- Traefik settings in k3s: https://docs.k3s.io/networking/networking-services
- ESO with the 1Password SDK: https://external-secrets.io/latest/provider/1password-sdk/
- ESO limited to one namespace: https://external-secrets.io/latest/guides/security-best-practices/
- 1Password service accounts: https://www.1password.dev/service-accounts/get-started, their request limits:
  https://www.1password.dev/service-accounts/rate-limits
- Pod Security Standards: https://kubernetes.io/docs/concepts/security/pod-security-standards/
- `pull_request_target`: https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target
