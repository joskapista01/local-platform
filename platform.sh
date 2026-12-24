#!/usr/bin/env bash
# The local cluster: create, stop, inspect. Run ./platform.sh without arguments for help.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

CLUSTER=local
ADMIN_CONFIG="${LOCAL_PLATFORM_KUBECONFIG:-$HOME/.kube/local-platform.yaml}"
REPO=https://github.com/joskapista01/local-platform

usage() {
  cat <<EOF
Usage: ./platform.sh <command>

  up [--revision <branch>]        create or start the cluster and let Argo CD install the rest from Git
                                  --revision tries a branch of this repo before you merge it
  status                          Argo CD applications and pods that are not running
  argocd                          address and admin password of the Argo CD UI
  agent-kubeconfig <file> [min]   kubeconfig with only the read-only ops agent identity (default 30 minutes)
  stop                            stop the cluster, keep its data
  down                            delete the cluster

Your admin kubeconfig is $ADMIN_CONFIG. ~/.kube/config is never changed.
EOF
}

die() { echo "error: $*" >&2; exit 1; }
kc() { kubectl --kubeconfig "$ADMIN_CONFIG" "$@"; }
exists() { k3d cluster get "$CLUSTER" >/dev/null 2>&1; }

# Reads stdin into a new file that only you can read.
write_private() {
  local tmp
  mkdir -p "$(dirname "$1")"
  tmp="$(mktemp "$1.XXXXXX")" # mktemp creates it with mode 600
  cat >"$tmp"
  mv -f "$tmp" "$1"
}

root_application() { # <revision>
  if [[ $1 == main ]]; then
    cat root/application.yaml
    return
  fi
  # On a branch, the child applications of this repo have to follow the same branch.
  kubectl patch --local -f root/application.yaml --type merge -o yaml -p "$(cat <<EOF
{"spec": {"source": {"targetRevision": "$1", "kustomize": {"patches": [{
  "target": {"kind": "Application", "labelSelector": "source=local-platform"},
  "patch": "[{\"op\": \"replace\", \"path\": \"/spec/source/targetRevision\", \"value\": \"$1\"}]"}]}}}}
EOF
)"
}

wait_synced() { # <application>...
  local app state deadline=$((SECONDS + 600))
  for app in "$@"; do
    echo "waiting for $app"
    until state="$(kc get application "$app" -n argocd --ignore-not-found \
      -o jsonpath='{.status.sync.status}/{.status.health.status}')" && [[ $state == Synced/Healthy ]]; do
      if ((SECONDS >= deadline)); then
        kc get application "$app" -n argocd -o jsonpath='{.status.conditions}{"\n"}{.status.operationState.message}{"\n"}' || true
        die "$app is ${state:-missing} after 10 minutes"
      fi
      sleep 3
    done
  done
}

up() {
  local revision=main
  case "${1:-}" in
    "") ;;
    --revision) revision="${2:?--revision needs a branch}" ;;
    *) die "unknown option $1" ;;
  esac
  [[ $revision =~ ^[A-Za-z0-9._/-]+$ ]] || die "unusual characters in revision '$revision'"
  for tool in docker k3d kubectl git; do
    command -v "$tool" >/dev/null || die "$tool is not installed"
  done
  docker info >/dev/null 2>&1 || die "Docker is not running"
  git ls-remote --exit-code --heads "$REPO" "$revision" >/dev/null || die "no branch $revision in $REPO"

  if exists; then
    k3d cluster start "$CLUSTER"
  else
    local args=(--config cluster/k3d.yaml)
    # The kubelet refuses cgroup v1 by default. Docker Desktop on WSL 2 normally has v2.
    if [[ $(docker info --format '{{.CgroupVersion}}') == 1 ]]; then
      args+=(--k3s-arg "--kubelet-arg=fail-cgroupv1=false@server:0")
    fi
    k3d cluster create "${args[@]}"
  fi
  k3d kubeconfig get "$CLUSTER" | write_private "$ADMIN_CONFIG"

  # Only the first install is a push. After that Argo CD manages itself from Git.
  if ! kc get application root -n argocd >/dev/null 2>&1; then
    echo "installing Argo CD"
    kc apply --server-side --force-conflicts -k argocd >/dev/null
    kc wait --for=condition=Established --timeout=60s \
      crd/applications.argoproj.io crd/appprojects.argoproj.io >/dev/null
    kc apply --server-side --force-conflicts -f root/apps/appprojects.yaml >/dev/null
  fi
  root_application "$revision" | kc apply -f - >/dev/null
  kc rollout status -n argocd statefulset/argocd-application-controller --timeout=300s >/dev/null
  wait_synced root argocd monitoring ops-agent
  status
}

status() {
  kc get applications -n argocd
  echo
  kc get pods -A --field-selector=status.phase!=Running,status.phase!=Succeeded
}

argocd() {
  echo "http://127.0.0.1:18080  user: admin"
  echo "password: $(kc get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d)"
}

agent_kubeconfig() {
  local file="${1:?agent-kubeconfig needs a file name}" minutes="${2:-30}" server ca token
  [[ $minutes =~ ^[1-9][0-9]+$ ]] || die "minutes must be a number, 10 or more"
  server="$(kc config view --raw --minify -o jsonpath='{.clusters[0].cluster.server}')"
  ca="$(kc config view --raw --minify -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')"
  token="$(kc create token ops-agent -n ops-agent --duration "${minutes}m")"
  write_private "$file" <<EOF
apiVersion: v1
kind: Config
current-context: ops-agent
clusters:
  - {name: $CLUSTER, cluster: {server: "$server", certificate-authority-data: "$ca"}}
users:
  - {name: ops-agent, user: {token: "$token"}}
contexts:
  - {name: ops-agent, context: {cluster: $CLUSTER, user: ops-agent}}
EOF
}

command="${1:-help}"
shift || true
case "$command" in
  up) up "$@" ;;
  status) status ;;
  argocd) argocd ;;
  agent-kubeconfig) agent_kubeconfig "$@" ;;
  stop) k3d cluster stop "$CLUSTER" ;;
  down)
    k3d cluster delete "$CLUSTER"
    rm -f "$ADMIN_CONFIG"
    ;;
  help | -h | --help) usage ;;
  *)
    usage >&2
    exit 2
    ;;
esac
