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
  admin delete pod e2e-run -n ops-agent --ignore-not-found --wait=false >/dev/null || true
  admin delete externalsecret,secretstore e2e-eso -n ops-agent --ignore-not-found --wait=false >/dev/null || true
  admin delete pod e2e-eso -n external-secrets --ignore-not-found --wait=false >/dev/null || true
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
  # Without a 1Password token, as in CI, this app cannot be healthy.
  admin get secret onepassword-token -n ops-agent >/dev/null 2>&1 ||
    states="${states/ops-agent-secrets=Synced\/Degraded/ops-agent-secrets=Synced\/Healthy}"
  ! grep -qv '=Synced/Healthy$' <<<"$states" && [[ $(wc -l <<<"$states") -ge 14 ]]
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

echo "# secrets from 1Password"
# A store with a fixed value stands in for 1Password, so this needs no account.
admin apply -f - >/dev/null <<EOF
apiVersion: external-secrets.io/v1
kind: SecretStore
metadata: {name: e2e-eso, namespace: ops-agent}
spec: {provider: {fake: {data: [{key: item/credential, value: e2e-value}]}}}
---
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata: {name: e2e-eso, namespace: ops-agent}
spec:
  secretStoreRef: {kind: SecretStore, name: e2e-eso}
  data: [{secretKey: token, remoteRef: {key: item/credential}}]
EOF
synced() { [[ $(admin get secret e2e-eso -n ops-agent -o jsonpath='{.data.token}' | base64 -d) == e2e-value ]]; }
check "ESO creates a Secret for the ops agent" retry 60 synced
eso_can() { [[ $(admin auth can-i "$1" "$2" -n "$3" --as=system:serviceaccount:external-secrets:external-secrets 2>/dev/null) == "$4" ]]; }
check "ESO can read Secrets in ops-agent" eso_can get secrets ops-agent yes
for ns in argocd shop external-secrets kube-system; do check "ESO cannot read Secrets in $ns" eso_can get secrets "$ns" no; done
check "ESO cannot create service account tokens" eso_can create serviceaccounts/token ops-agent no
pod e2e-eso "sleep 600" | sed 's/namespace: shop/namespace: external-secrets/' | admin apply -f - >/dev/null
admin wait -n external-secrets --for=condition=Ready pod/e2e-eso --timeout=120s >/dev/null
from_eso() { admin exec -n external-secrets e2e-eso -- timeout 10 nc -w 5 "$1" "$2" </dev/null; }
eso_blocked() { ! from_eso "$1" "$2"; }
check "ESO's namespace can reach 1Password" retry 30 from_eso my.1password.com 443
check "ESO's namespace cannot reach Alertmanager" eso_blocked alertmanager.monitoring.svc.cluster.local 9093

echo "# alert path"
pod e2e-crash "echo 'e2e last words'; exit 1" | admin apply -f - >/dev/null
alerting() {
  curl -fsS 'http://127.0.0.1:19093/api/v2/alerts?filter=agent=investigate' | grep -q '"container":"e2e-crash"'
}
check "crash loop in shop reaches Alertmanager" retry 180 alerting

echo "# logs and Grafana"
login="admin:$(admin exec -n grafana deployment/grafana -c grafana -- cat /var/lib/grafana/admin-password)"
grafana() { curl -fsS -u "$login" "http://grafana.localhost$1" "${@:2}"; }
loki_has() { # <LogQL>
  grafana /api/datasources/proxy/uid/loki/loki/api/v1/query_range -G --data-urlencode "query=$1" | grep '"values"'
}
needs_login() { [[ $(curl -s -o /dev/null -w '%{http_code}' http://grafana.localhost/api/search) == 401 ]]; }
argocd_state() { curl -fsS 'http://127.0.0.1:19090/api/v1/query?query=argocd_app_info' | grep '"name":"grafana"'; }
check "Grafana answers at grafana.localhost" retry 60 grafana /api/dashboards/uid/ops-agent-test-app
check "Grafana needs a login" needs_login
for source in prometheus loki; do check "Grafana reaches $source" grafana "/api/datasources/uid/$source/health"; done
check "Prometheus knows the state of the Argo CD apps" retry 60 argocd_state
check "log of a crashed pod reaches Loki" retry 60 loki_has '{namespace="shop", pod="e2e-crash"} |= "e2e last words"'
check "events reach Loki" retry 60 loki_has '{source="event"} |= "e2e-crash"'
check "app pod cannot reach Loki" blocked loki.logs.svc.cluster.local 3100
check "app pod cannot send telemetry" blocked alloy.logs.svc.cluster.local 4318
# A pod with the label of a run, so the network policies of real runs apply.
event='{"resourceLogs":[{"resource":{"attributes":[{"key":"k8s.job.name","value":{"stringValue":"e2e-run"}}]},
  "scopeLogs":[{"logRecords":[{"body":{"stringValue":"e2e"},
  "attributes":[{"key":"user.email","value":{"stringValue":"e2e@example.com"}}]}]}]}]}'
pod e2e-run "sleep 600" | sed 's/namespace: shop/namespace: ops-agent, labels: {app: ops-agent-run}/' | admin apply -f - >/dev/null
admin wait -n ops-agent --for=condition=Ready pod/e2e-run --timeout=120s >/dev/null
in_run() { admin exec -n ops-agent e2e-run -- timeout 5 "$@"; }
send() { in_run wget -qO- --header "Content-Type: application/json" --post-data "$event" http://alloy.logs:4318/v1/logs; }
check "a run can send telemetry" retry 30 send
check "telemetry reaches Loki" retry 60 loki_has '{k8s_job_name="e2e-run"}'
anonymous() { ! loki_has '{k8s_job_name="e2e-run"} | user_email != ""'; }
check "telemetry is stored without the user's address" anonymous
run_blocked() { ! in_run nc -w 3 "$1" "$2" </dev/null; }
check "a run cannot reach Loki directly" run_blocked loki.logs.svc.cluster.local 3100

echo "# queries of the ops agent"
query() { # <tool> <arguments>
  in_run wget -qO- --header "Content-Type: application/json" http://query-mcp.query-mcp:8000/mcp --post-data \
    "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}" | tee "$tmp/answer"
}
finds() { query "$1" "$2" | grep -F "$3"; }
nothing() { query "$1" "$2" >/dev/null && grep -F '"text": "no data"' "$tmp/answer"; }
check "a run can search the logs of shop" retry 30 finds search_logs '{"contains":"e2e last words"}' "e2e-crash/e2e-crash"
check "a run can read the events of shop" finds search_logs '{"source":"events","contains":"e2e-crash"}' "Pod/e2e-crash"
check "a run can read the metrics of shop" retry 60 finds query_metrics '{"promql":"container_memory_working_set_bytes"}' "namespace=shop"
check "another namespace is refused for logs" finds search_logs '{"namespace":"argocd"}' "unknown arguments"
check "another namespace is refused for metrics" finds query_metrics '{"promql":"kube_pod_status_phase{namespace=\"argocd\"}"}' "query refused"
check "cluster-wide series do not exist" nothing query_metrics '{"promql":"argocd_app_info or up"}'
check "every query is in the audit log" retry 60 loki_has '{namespace="query-mcp"} |= "audit" |= "e2e last words"'
check "app pod cannot use the query server" blocked query-mcp.query-mcp.svc.cluster.local 8000

echo "# search in runbooks"
search() { # <tool> <arguments> <text in the answer>
  in_run wget -qO- --header "Content-Type: application/json" http://runbooks.runbooks:8000/mcp --post-data \
    "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}" | grep -F "$3"
}
in_server() { admin exec -n runbooks deployment/runbooks -c server -- "$@"; }
as_role() { in_server python3 -c "import psycopg; psycopg.connect('host=/var/run/postgresql dbname=postgres user=$1')"; }
not_as_role() { local why; ! why="$(as_role "$1" 2>&1)" && grep "Peer authentication failed" <<<"$why"; }
no_way_out() { ! in_server python3 -c "import socket; socket.create_connection(('$1', $2), 5)"; }
check "a run can search the runbooks" retry 60 search search_runbooks '{"query":"OOMKilled during the cache warm-up"}' "[rb-shop-api-memory]"
check "a run cannot read documents of another team" search read_runbook '{"id":"rb-payments-memory"}' "no document with this id"
check "the search server connects as reader" as_role reader
for role in indexer postgres; do check "the search server cannot connect as $role" not_as_role "$role"; done
check "the search server cannot reach the internet" no_way_out 1.1.1.1 443
check "the search server cannot reach the API server" no_way_out kubernetes.default.svc.cluster.local 443
check "every search is in the audit log" retry 60 loki_has '{namespace="runbooks"} |= "audit" |= "cache warm-up"'
check "app pod cannot use the search server" blocked runbooks.runbooks.svc.cluster.local 8000

exit "$failed"
