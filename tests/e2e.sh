#!/usr/bin/env bash
# Checks the guardrails and the alert path on the running cluster. Uses short-lived test pods in the shop namespace.
# shellcheck disable=SC2317,SC2329 # most functions are called through check and retry
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

ADMIN="${LOCAL_PLATFORM_KUBECONFIG:-$HOME/.kube/local-platform.yaml}"
IMAGE=rancher/mirrored-library-busybox:1.37.0 # comes from the same registry as k3s itself
tmp="$(mktemp -d)"
failed=0
admin() { kubectl --kubeconfig "$ADMIN" "$@"; }
agent() { kubectl --kubeconfig "$tmp/agent" "$@"; }
check() { # <description> <command>...
  local what="$1"
  shift
  if "$@" >"$tmp/out" 2>&1; then echo "ok    $what"; else
    echo "FAIL  $what"
    sed 's/^/      /' "$tmp/out"
    failed=1
  fi
}
cleanup() {
  admin delete pod e2e-crash e2e-net -n shop --ignore-not-found --wait=false >/dev/null || true
  admin delete application e2e-rogue e2e-default -n argocd --ignore-not-found --wait=false >/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT

pod() { # <name> <shell command>
  cat <<EOF
apiVersion: v1
kind: Pod
metadata: {name: $1, namespace: shop}
spec:
  automountServiceAccountToken: false
  terminationGracePeriodSeconds: 1
  securityContext: {runAsNonRoot: true, runAsUser: 65534, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: $1
      image: $IMAGE
      command: [sh, -c, "$2"]
      resources: {requests: {cpu: 10m, memory: 16Mi}, limits: {memory: 32Mi}}
      securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
EOF
}
application() { # <name> <project> <repo> <path> <namespace>
  cat <<EOF
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata: {name: $1, namespace: argocd}
spec:
  project: $2
  source: {repoURL: "$3", targetRevision: HEAD, path: "$4"}
  destination: {server: https://kubernetes.default.svc, namespace: $5}
EOF
}
can() { [[ $(agent auth can-i "$1" "$2" -n "$3" 2>/dev/null) == yes ]]; }
cannot() { [[ $(agent auth can-i "$1" "$2" -n "$3" 2>/dev/null) == no ]]; }
retry() { # <seconds> <command>...
  local end=$((SECONDS + $1))
  shift
  until "$@"; do ((SECONDS < end)) || return 1; sleep 3; done
}

echo "# apps"
healthy() {
  local states
  states="$(admin get applications -n argocd -o jsonpath='{range .items[*]}{.metadata.name}={.status.sync.status}/{.status.health.status}{"\n"}{end}')"
  echo "$states"
  ! grep -qv '=Synced/Healthy$' <<<"$states" && [[ $(wc -l <<<"$states") -ge 6 ]]
}
check "every app is synced and healthy" retry 300 healthy

echo "# ops agent identity"
admin config view --raw --minify >"$tmp/agent"
agent config unset users >/dev/null
agent config set-credentials ops-agent --token="$(admin create token ops-agent -n ops-agent --duration=10m)" >/dev/null
agent config set-context --current --user=ops-agent >/dev/null
while read -r verb resource; do
  check "agent can $verb $resource in shop" can "$verb" "$resource" shop
done <<EOF
list pods
get pods/log
list events
list deployments.apps
EOF
while read -r verb resource; do
  check "agent cannot $verb $resource in shop" cannot "$verb" "$resource" shop
done <<EOF
get secrets
create pods
delete pods
patch deployments.apps
create pods/exec
create pods/portforward
EOF
for ns in argocd monitoring kube-system; do check "agent cannot list pods in $ns" cannot list pods "$ns"; done
check "agent cannot list namespaces" cannot list namespaces ""

echo "# namespace limits"
refused() { ! admin apply --dry-run=server -f - <<<"$1" >"$tmp/refused" 2>&1 && grep -q "$2" "$tmp/refused"; }
check "privileged pod is refused" refused "$(pod e2e-priv true | sed 's/allowPrivilegeEscalation: false/privileged: true/')" PodSecurity
check "pod above the memory quota is refused" refused "$(pod e2e-big true | sed 's/memory: 32Mi/memory: 4Gi/')" "exceeded quota"
pod e2e-net "sleep 600" | admin apply -f - >/dev/null
admin wait -n shop --for=condition=Ready pod/e2e-net --timeout=120s >/dev/null
in_pod() { admin exec -n shop e2e-net -- "$@"; }
blocked() { ! in_pod timeout 5 nc -w 3 "$1" "$2" </dev/null; }
check "pod can resolve names" retry 30 in_pod nslookup kubernetes.default.svc.cluster.local
check "pod cannot reach Alertmanager" blocked alertmanager.monitoring.svc.cluster.local 9093
check "pod cannot reach the API server" blocked kubernetes.default.svc.cluster.local 443

echo "# Argo CD projects"
rejected() { admin get application "$1" -n argocd -o jsonpath='{.status.conditions[*].message}' | grep -q "not permitted"; }
repo=https://github.com/joskapista01/local-platform
application e2e-rogue ops-agent-test-app "$repo" gitops/ops-agent kube-system | admin apply -f - >/dev/null
application e2e-default default "$repo" gitops/ops-agent shop | admin apply -f - >/dev/null
check "app project cannot use another repo or namespace" retry 60 rejected e2e-rogue
check "default project cannot deploy anything" retry 60 rejected e2e-default

echo "# alert path"
pod e2e-crash "exit 1" | admin apply -f - >/dev/null
alerting() {
  curl -fsS 'http://127.0.0.1:19093/api/v2/alerts?filter=agent=investigate' | grep -q '"container":"e2e-crash"'
}
check "crash loop in shop reaches Alertmanager" retry 180 alerting

exit "$failed"
