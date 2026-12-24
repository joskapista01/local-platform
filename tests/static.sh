#!/usr/bin/env bash
# Renders every folder Argo CD deploys and validates the result against the Kubernetes and Argo CD schemas.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

shellcheck platform.sh tests/*.sh .claude/skills/*/*.sh
shellcheck --shell=bash completion.bash
python3 -m pytest -q gitops/ops-agent gitops/query-mcp
for dir in install/argocd gitops/*/; do
  echo "# $dir"
  kubectl kustomize "$dir" | kubeconform -strict -summary -kubernetes-version 1.37.4 \
    -skip CustomResourceDefinition \
    -schema-location default \
    -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'
done
