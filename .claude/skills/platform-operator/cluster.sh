#!/usr/bin/env bash
# Checks for the platform-operator skill. Works without Claude too. Only `sync` changes something.
set -euo pipefail

CLUSTER=local
ADMIN_CONFIG="${LOCAL_PLATFORM_KUBECONFIG:-$HOME/.kube/local-platform.yaml}"

usage() {
  cat <<EOF
Usage: cluster.sh <command>

  apps            Argo CD applications, and the reason for each one that is not Synced and Healthy
  ingress         Traefik, the ingresses and whether http://grafana.localhost answers
  secrets         whether the ExternalSecrets were copied from 1Password, never their values
  sync <app>      ask Argo CD to look at Git now instead of within a minute
  sync tokens     copy the ops agent's tokens from 1Password now instead of within an hour
EOF
}

die() { echo "error: $*" >&2; exit 1; }
kc() { kubectl --kubeconfig "$ADMIN_CONFIG" --request-timeout=15s "$@"; }

require_cluster() {
  [[ -f $ADMIN_CONFIG ]] || die "no cluster yet, $ADMIN_CONFIG does not exist. Create it with ./platform.sh up"
  kc get --raw /readyz >/dev/null 2>&1 ||
    die "the cluster does not answer. Is Docker running? After a reboot or a stop, start it with ./platform.sh up"
}

apps() {
  kc get applications -n argocd
  # shellcheck disable=SC2016  # $app is a variable of the template
  kc get applications -n argocd -o go-template='{{range $app := .items}}
{{- $ok := false}}{{with .status}}{{if and .sync .health}}{{if and (eq .sync.status "Synced") (eq .health.status "Healthy")}}{{$ok = true}}{{end}}{{end}}{{end}}
{{- if not $ok}}
{{.metadata.name}}:
{{- with .status}}{{range .conditions}}
  {{.type}}: {{.message}}{{end}}
{{- with .operationState}}{{if ne .phase "Succeeded"}}
  last sync {{.phase}}: {{.message}}{{end}}{{end}}
{{- range .resources}}{{$r := .}}{{with .health}}{{if and .status (ne .status "Healthy")}}
  {{$r.kind}} {{$r.name}}: {{.status}}{{with .message}}, {{.}}{{end}}{{end}}{{end}}
{{- if eq (print .status) "OutOfSync"}}
  {{.kind}} {{.name}}: OutOfSync{{end}}{{end}}{{end}}
{{end}}{{end}}'
}

ingress() {
  local args
  # k3s writes its start arguments on the node. They cannot change while the cluster exists.
  args="$(kc get nodes -o jsonpath='{.items[0].metadata.annotations.k3s\.io/node-args}')"
  if [[ $args =~ disable[^-]*traefik ]]; then
    echo "OLD CLUSTER: it was created with Traefik disabled, so no ingress can work."
    echo "Syncs, restarts and ./platform.sh up do not change that. Only a rebuild does: ./platform.sh down, then up."
    return
  fi
  kc get deployment traefik -n kube-system ||
    echo "Traefik is not installed. On a new cluster, wait a minute. Otherwise look at the jobs in kube-system."
  echo
  kc get ingress -A
  echo
  if curl -fsS -o /dev/null --max-time 10 --resolve grafana.localhost:80:127.0.0.1 http://grafana.localhost/api/health; then
    echo "http://grafana.localhost answers"
  else
    echo "http://grafana.localhost does not answer. Published ports of the node:"
    docker port "k3d-$CLUSTER-server-0"
  fi
}

secrets() {
  kc get crd externalsecrets.external-secrets.io >/dev/null 2>&1 ||
    die "External Secrets Operator is not installed. See the Argo CD app external-secrets"
  kc get secretstores.external-secrets.io,externalsecrets.external-secrets.io -A -o go-template='{{range .items}}
{{- .kind}} {{.metadata.namespace}}/{{.metadata.name}}:
{{- with .status}}{{range .conditions}} {{.type}}={{.status}} {{.reason}}, {{.message}}{{end}}
{{- with .refreshTime}} (last copy {{.}}){{end}}{{else}} no status yet{{end}}
{{end}}'
}

sync() {
  [[ ${1:-} =~ ^[a-z][a-z0-9-]*$ ]] || die "sync needs the name of an application, or 'tokens'"
  if [[ $1 == tokens ]]; then
    kc annotate externalsecrets.external-secrets.io -n ops-agent --all "force-sync=$(date +%s)" --overwrite
  else
    kc annotate application -n argocd "$1" argocd.argoproj.io/refresh=normal --overwrite
  fi
}

command="${1:-help}"
shift || true
case "$command" in
  apps | ingress | secrets | sync)
    require_cluster
    "$command" "$@"
    ;;
  help | -h | --help) usage ;;
  *)
    usage >&2
    exit 2
    ;;
esac
