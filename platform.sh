#!/usr/bin/env bash
# Installs the k3d cluster and Argo CD, nothing else. Argo CD installs the rest from gitops/.
# Run ./platform.sh without arguments for help.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

CLUSTER=local
ADMIN_CONFIG="${LOCAL_PLATFORM_KUBECONFIG:-$HOME/.kube/local-platform.yaml}"
REPO=https://github.com/joskapista01/local-platform
# Where 1Password keeps the token of the service account that the cluster uses. A reference, not a secret.
TOKEN_REF="${LOCAL_PLATFORM_OP_REF:-op://Personal/ai-lab-service-account/credential}"

usage() {
  cat <<EOF
Usage: ./platform.sh <command>

  up [--revision <branch>]        create or start the cluster and install Argo CD, which
                                  installs everything else from gitops/
                                  --revision tries a branch of this repo before you merge it
  token                           read the 1Password service account token again, after you replaced it
  status                          Argo CD applications and pods that are not running
  argocd                          address and admin password of the Argo CD UI
  grafana                         address and admin password of Grafana
  stop                            stop the cluster, keep its data
  down                            delete the cluster

Your admin kubeconfig is $ADMIN_CONFIG. ~/.kube/config is never changed.
The 1Password token comes from $TOKEN_REF. Set LOCAL_PLATFORM_OP_REF to change that.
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
    cat install/root.yaml
    return
  fi
  # On a branch, the child applications of this repo have to follow the same branch.
  kubectl patch --local -f install/root.yaml --type merge -o yaml -p "$(cat <<EOF
{"spec": {"source": {"targetRevision": "$1", "kustomize": {"patches": [{
  "target": {"kind": "Application", "labelSelector": "source=local-platform"},
  "patch": "[{\"op\": \"replace\", \"path\": \"/spec/source/targetRevision\", \"value\": \"$1\"}]"}]}}}}
EOF
)"
}

# Prints the token and signs op out again, also after a failure or Ctrl-C. An approval covers every vault you can open and
# lasts until op was idle for 10 minutes, so do not leave it open. Runs in a subshell: the traps end with it.
read_token() { # <op command>
  local op="$1"
  trap '"$op" signout >/dev/null 2>&1 || echo "note: $op signout failed. Lock the 1Password app to end the approval." >&2' EXIT
  trap 'exit 130' INT TERM
  "$op" read "$TOKEN_REF" | tr -d '\r\n'
}

# Gives the cluster its one bootstrap secret: the token External Secrets Operator reads 1Password with.
# It goes from op to kubectl through pipes, never to disk, to the screen or into a process argument.
store_token() {
  local op="" candidate token
  # In WSL, op or op.exe can be a link to the Windows CLI, which can ask the 1Password app to unlock.
  for candidate in op op.exe; do
    if command -v "$candidate" >/dev/null; then op="$candidate"; break; fi
  done
  [[ $op ]] || { echo "the 1Password CLI (op) is not installed" >&2; return 1; }
  echo "reading $TOKEN_REF with $op, 1Password may ask you to approve"
  token="$(read_token "$op")" || { echo "$op could not read $TOKEN_REF" >&2; return 1; }
  [[ $token == ops_* ]] || { echo "$TOKEN_REF is not a service account token, those start with ops_" >&2; return 1; }
  # Argo CD creates this namespace too, but later.
  kc get namespace ops-agent >/dev/null 2>&1 || kc create namespace ops-agent >/dev/null || return 1
  # Server-side apply, because a client-side one would copy the token into an annotation.
  printf %s "$token" |
    kc create secret generic onepassword-token -n ops-agent --from-file=token=/dev/stdin --dry-run=client -o yaml |
    kc apply --server-side --force-conflicts -f - >/dev/null || return 1
  # The operator keeps using the token it started with.
  if kc get deployment external-secrets -n external-secrets >/dev/null 2>&1; then
    kc rollout restart deployment/external-secrets -n external-secrets >/dev/null || return 1
  fi
  echo "stored the 1Password token in the cluster"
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
    [[ $(docker port "k3d-$CLUSTER-server-0" 30880 2>/dev/null) ]] ||
      echo "note: this cluster is older than http://grafana.localhost and does not publish it. See Upgrade in README.md."
  else
    local args=(--config install/k3d.yaml)
    # The kubelet refuses cgroup v1 by default. Docker Desktop on WSL 2 normally has v2.
    if [[ $(docker info --format '{{.CgroupVersion}}') == 1 ]]; then
      args+=(--k3s-arg "--kubelet-arg=fail-cgroupv1=false@server:0")
    fi
    k3d cluster create "${args[@]}"
  fi
  k3d kubeconfig get "$CLUSTER" | write_private "$ADMIN_CONFIG"

  if ! kc get secret onepassword-token -n ops-agent >/dev/null 2>&1; then
    store_token || echo "note: going on without 1Password. Fix this and run ./platform.sh token, or create the ops" \
      "agent's tokens by hand, see gitops/ops-agent/README.md." >&2
  fi

  # Only the first install is a push. After that Argo CD manages itself from Git.
  if ! kc get application root -n argocd >/dev/null 2>&1; then
    echo "installing Argo CD"
    kc apply --server-side --force-conflicts -k install/argocd >/dev/null
    kc wait --for=condition=Established --timeout=60s \
      crd/applications.argoproj.io crd/appprojects.argoproj.io >/dev/null
    kc apply --server-side --force-conflicts -f gitops/apps/appprojects.yaml >/dev/null
  fi
  root_application "$revision" | kc apply -f - >/dev/null
  for workload in statefulset/argocd-application-controller deployment/argocd-{redis,repo-server,server}; do
    kc rollout status -n argocd "$workload" --timeout=300s >/dev/null
  done
  echo "Argo CD is running at http://127.0.0.1:18080 and installs the apps from Git now."
  echo "./platform.sh status shows the progress, ./platform.sh argocd the login."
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

grafana() {
  echo "http://grafana.localhost  user: admin"
  echo "password: $(kc exec -n grafana deployment/grafana -c grafana -- cat /var/lib/grafana/admin-password)"
}

command="${1:-help}"
shift || true
case "$command" in
  up) up "$@" ;;
  token) store_token || die "the 1Password token was not stored" ;;
  status) status ;;
  argocd) argocd ;;
  grafana) grafana ;;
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
