# local-platform

One general-purpose local Kubernetes cluster (k3d), with Argo CD, defined as code. Each project gets its own namespace
and permissions on it. Labs that break the cluster itself should use a throwaway k3d cluster instead.

```mermaid
flowchart LR
  you[You] -- merge --> platform[local-platform repo]
  you -- merge --> app[ops-agent-test-app repo]
  subgraph k3d["k3d cluster 'local'"]
    argo[Argo CD] --> mon[monitoring: Prometheus, Alertmanager]
    argo --> shop[shop: the test app]
    shop --> mon
  end
  platform -- polled every minute --> argo
  app -- polled every minute --> argo
  agent[Ops agent on the laptop] -- read-only --> shop
  mon -- alerts, polled --> agent
```

Argo CD pulls from GitHub, so nothing outside the laptop needs access to the cluster. No credentials are stored here:
both repos are public.

## Setup

You need Docker, [k3d](https://k3d.io), kubectl and git. On Windows, run this in WSL 2 with Docker Desktop.

```
./platform.sh up
```

| What | Where |
|---|---|
| Argo CD | http://127.0.0.1:18080, login from `./platform.sh argocd` |
| Prometheus | http://127.0.0.1:19090 |
| Alertmanager | http://127.0.0.1:19093 |
| Admin kubeconfig | `~/.kube/local-platform.yaml`; `~/.kube/config` is never changed |

All ports bind to 127.0.0.1. 19090 and 19093 are the ports the old Lab 002 cluster used, so delete that one first
(`k3d cluster delete ops-lab`).

Run `up` again after a reboot. `stop` pauses the cluster, `down` deletes it, and everything in Git comes back with `up`.

## Layout

| Folder | Content |
|---|---|
| `cluster/` | k3d config |
| `argocd/` | Argo CD, pinned by commit. It upgrades itself when a version change is merged |
| `root/` | The app of apps. `root/apps/kustomization.yaml` lists everything that runs on the cluster |
| `platform/` | Shared services: monitoring, and the ops agent's identity |
| `projects/<name>/` | What one project is granted: namespace, quota, network policy, access, Argo CD project |

## Add a project

1. Copy `projects/ops-agent-test-app`, and change the names, the repo and the path.
2. List the folder in `root/apps/kustomization.yaml`.
3. Open a PR. To try it first: `./platform.sh up --revision <branch>`. After the merge, `./platform.sh up` goes back to `main`.

To let the ops agent investigate a namespace, keep the label `ops-agent: investigate` (its alerts start the agent) and
`access.yaml` (the agent can read it).

## Guardrails

- **An app repo cannot widen its own rights.** Its Argo CD project allows only Deployments, Services and ConfigMaps in its
  own namespace. Permissions, quotas and network policies are changed here.
- **The built-in Argo CD project is emptied**, so an Application that names no project deploys nothing.
- **Workloads are boxed in:** restricted Pod Security, a memory and CPU quota, traffic only inside the namespace plus DNS.
- **The ops agent only reads:** pods, logs, events, services, config maps and deployments, only in namespaces that bind it.
  No Secrets, no exec. `./platform.sh agent-kubeconfig <file>` gives a kubeconfig with a 30-minute token.

**Merging to `main` in this repo is cluster admin on your laptop's cluster.** Protect `main`. Also, anything on the
laptop can open Prometheus and Alertmanager, which have no login.

## Tests

`tests/static.sh` validates all manifests (needs shellcheck and kubeconform). `tests/e2e.sh` checks the guardrails and the
alert path on the running cluster; it adds short-lived pods to `shop`, and one of them raises a real alert, so stop the
ops agent first. CI runs both on every PR, on a fresh cluster on a GitHub-hosted runner.

## Sources (checked 2026-12-24)

- App of apps: https://argo-cd.readthedocs.io/en/stable/operator-manual/cluster-bootstrapping/
- Argo CD projects: https://argo-cd.readthedocs.io/en/stable/user-guide/projects/
- k3d config file: https://k3d.io/stable/usage/configfile/
- Pod Security Standards: https://kubernetes.io/docs/concepts/security/pod-security-standards/
