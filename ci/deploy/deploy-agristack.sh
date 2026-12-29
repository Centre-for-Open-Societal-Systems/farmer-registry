#!/usr/bin/env bash
# Install or upgrade one registry on the Open Agri Stack server with the chart archive this build packaged, and with its
# values from environments/agristack of oan-helm main. Called by ci/pipelines/agristack.groovy; it refuses any other server.
set -euo pipefail

if [ "$#" -ne 3 ]; then
  echo 'usage: deploy-agristack.sh <release> <namespace> <values-file-name>' >&2
  exit 2
fi
release=$1
namespace=$2
values_name=$3
: "${KUBECONFIG:?KUBECONFIG must name the bound Open Agri Stack kubeconfig}"
[ -f "$KUBECONFIG" ] && [ -r "$KUBECONFIG" ] || { echo 'STOP: kubeconfig is not a readable file' >&2; exit 1; }
[[ "$values_name" =~ ^[A-Za-z0-9._-]+\.yaml$ ]] || { echo 'STOP: values file must be a YAML file name' >&2; exit 1; }

shopt -s nullglob
archives=(built-chart/*.tgz)
[ "${#archives[@]}" -eq 1 ] && [ -f "${archives[0]}" ] || {
  echo 'STOP: built-chart must contain exactly one chart archive' >&2
  exit 1
}

mapfile -t servers < <(sed -nE 's/\r$//; /^[[:space:]]*server:[[:space:]]*/p' "$KUBECONFIG")
[ "${#servers[@]}" -eq 1 ] && [[ "${servers[0]}" =~ ^[[:space:]]*server:[[:space:]]*https://10\.0\.1\.170:6443[[:space:]]*$ ]] || {
  echo 'STOP: kubeconfig must contain exactly one server, https://10.0.1.170:6443' >&2
  exit 1
}

commit=$(git ls-remote https://github.com/Centre-for-Open-Societal-Systems/oan-helm.git refs/heads/main | cut -f1)
[[ "$commit" =~ ^[0-9a-f]{40}$ ]] || { echo 'STOP: could not resolve oan-helm main commit' >&2; exit 1; }
printf 'oan-helm main: %s\n' "$commit"

work=$(mktemp -d "$PWD/.agristack-deploy.XXXXXX")
trap 'rm -rf "$work"' EXIT
values="$work/$values_name"
curl -fsSL --retry 3 -o "$values" \
  "https://raw.githubusercontent.com/Centre-for-Open-Societal-Systems/oan-helm/$commit/environments/agristack/values/$values_name"

HELM_IMAGE=${HELM_IMAGE:-alpine/helm:3.19.0}
helm() {
  docker run --rm --network host -u "$(id -u):$(id -g)" -e HOME=/tmp -e KUBECONFIG=/kubeconfig \
    -v "$KUBECONFIG:/kubeconfig:ro" -v "$PWD:$PWD" -w "$PWD" \
    "$HELM_IMAGE" "$@"
}

echo "== upgrade $release in $namespace"
# No --atomic: a failed first install would be removed again, and with it what went wrong. No --wait-for-jobs: the
# preparation Jobs delete themselves soon after they finish, and Helm would then fail on the missing Job.
if ! helm upgrade --install "$release" "${archives[0]}" -n "$namespace" -f "$values" --wait --timeout 20m; then
  helm status "$release" -n "$namespace" || true
  exit 1
fi
