#!/usr/bin/env bash
# Deploy the pinned chart (ci/deploy/oan-chart-prod.json) to prod: ATI's oan-cluster, release farmer-registry in
# namespace farmer. Run by ci/pipelines/prod.groovy on the Jenkins controller, the only Jenkins host whose address ATI
# allows, or by hand from any allowed host:
#
#   KUBECONFIG=<prod kubeconfig> ci/deploy/deploy-prod.sh            # upgrade
#   KUBECONFIG=<prod kubeconfig> DRY_RUN=1 ci/deploy/deploy-prod.sh  # server dry run, nothing applied
#
# Values, in order: oan-helm's environments/ati at the pinned commit (the domain, the release's web addresses, its own
# values), each checked against its sha256, then this repository's prod layers, then the dashboard API layer written
# from ci/deploy/dashboard-api-prod.json (its image is checked in the render before the upgrade and on the pods after
# it: ci/deploy/dashboard_api_prod.py, ci/dashboard/verify-prod.sh). The release must already exist and is
# never moved to an older chart. Helm runs from a pinned image (the controller has no helm); --atomic rolls a failed
# upgrade back, which restores images only: database changes made by the db-seed hook stay.
# Then the dashboard UI, its own release farmer-registry-dashboard: ci/deploy/deploy-prod-dashboard-ui.sh from
# ci/deploy/dashboard-ui-prod.json (nothing while that pin is disabled). Both pins are checked before anything changes.
set -euo pipefail
: "${KUBECONFIG:?bind the prod kubeconfig (Jenkins credential prod-farmer-kubeconfig)}"
export DELIVERY_ENVIRONMENT=prod HELM_NAMESPACE=farmer HELM_RELEASE=farmer-registry
HELM_IMAGE=${HELM_IMAGE:-alpine/helm:3.19.0}
work=$(mktemp -d "$PWD/.prod-deploy.XXXXXX")
trap 'rm -rf "$work"' EXIT

helm() {
  docker run --rm --network host -u "$(id -u):$(id -g)" -e HOME=/tmp -e KUBECONFIG=/kubeconfig \
    -v "$KUBECONFIG:/kubeconfig:ro" -v "$PWD:$PWD" -w "$PWD" "$HELM_IMAGE" "$@"
}
fetch() {  # fetch <url> <sha256> <path>
  curl -fsSL --retry 3 -o "$3" "$1"
  [ "$(sha256sum "$3" | cut -d' ' -f1)" = "$2" ] || { echo "STOP: $1 does not match its pinned sha256" >&2; exit 1; }
}

echo "== cluster"
python3 - "$KUBECONFIG" "${KUBECONFIG_CREDENTIAL:-prod-farmer-kubeconfig}" <<'EOF'
import sys
import yaml
sys.path.insert(0, 'ci')
from environments import validate_cluster
with open(sys.argv[1], encoding='utf-8') as config:
    validate_cluster('prod', sys.argv[2], yaml.safe_load(config))
print('   kubeconfig points at prod only')
EOF

echo "== chart"
python3 ci/deploy/oan_chart.py require-deployable prod > /dev/null
pin=ci/deploy/oan-chart-prod.json
version=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['version'])" "$pin")
digest=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['sha256'])" "$pin")
chart="$work/openg2p-farmer-registry-$version.tgz"
fetch "$(python3 ci/deploy/oan_chart.py url)" "$digest" "$chart"
python3 ci/deploy/oan_chart.py verify "$chart"

echo "== values"
mkdir -p "$work/values" "$work/install"
flags=()
n=0
while read -r url sha; do
  n=$((n + 1))
  file="$work/values/$n-$(basename "$url")"
  fetch "$url" "$sha" "$file"
  flags+=(-f "$file")
  echo "   $url"
done < <(python3 ci/deploy/oan_chart.py values-files prod)
for layer in farmer-location farmer-dci-signing farmer-identity; do
  flags+=(-f "helm/environments/prod/$layer.yaml")
  echo "   helm/environments/prod/$layer.yaml"
done
# Last, so no layer above can change it: the dashboard API image promoted from dashboard-api main (or disabled).
python3 ci/deploy/dashboard_api_prod.py check
python3 ci/deploy/dashboard_api_prod.py values "$work/values/dashboard-api.yaml"
flags+=(-f "$work/values/dashboard-api.yaml")
echo "   ci/deploy/dashboard-api-prod.json"
python3 ci/deploy/dashboard_ui_prod.py check   # before the registry changes: a bad UI pin stops here

echo "== running release"
helm status "$HELM_RELEASE" -n "$HELM_NAMESPACE" -o json > "$work/status.json"
helm get values "$HELM_RELEASE" -n "$HELM_NAMESPACE" -o yaml > "$work/running-values.yaml"
python3 ci/environments.py prod --status "$work/status.json" --values "$work/running-values.yaml"
helm get metadata "$HELM_RELEASE" -n "$HELM_NAMESPACE" -o json > "$work/metadata.json"
python3 ci/deploy/oan_chart.py require-current prod "$work/metadata.json"

echo "== hosts"
# oan-helm's own check, from the same commit as the values: every web address must be <name>-oan.<baseDomain>.
commit=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['values']['commit'])" "$pin")
curl -fsSL --retry 3 -o "$work/install/hosts-check.sh" \
  "https://raw.githubusercontent.com/Centre-for-Open-Societal-Systems/oan-helm/$commit/environments/ati/install/hosts-check.sh"
cp "$work/values/1-domain.yaml" "$work/values/domain.yaml"
helm template "$HELM_RELEASE" "$chart" -n "$HELM_NAMESPACE" "${flags[@]}" > "$work/render.yaml"
sh "$work/install/hosts-check.sh" < "$work/render.yaml"

echo "== dashboard API (render)"
python3 ci/deploy/dashboard_api_prod.py check-render "$work/render.yaml"

if [ "${DRY_RUN:-0}" = 1 ]; then
  echo "== dry run (nothing applied)"
  helm upgrade "$HELM_RELEASE" "$chart" -n "$HELM_NAMESPACE" "${flags[@]}" --dry-run=server --hide-secret \
    | awk '/^kind: /{k=$2} /^  name: /{if(k){print k, $2; k=""}}' | sort | uniq -c | sort -k2
  # The dashboard UI release, as prod-deploy would deliver it after the registry (nothing when its pin is disabled).
  DRY_RUN=1 bash ci/deploy/deploy-prod-dashboard-ui.sh
  exit 0
fi

echo "== upgrade to openg2p-farmer-registry $version"
helm upgrade "$HELM_RELEASE" "$chart" -n "$HELM_NAMESPACE" "${flags[@]}" --atomic --wait --timeout 30m
helm history "$HELM_RELEASE" -n "$HELM_NAMESPACE" --max 2
kubectl -n "$HELM_NAMESPACE" logs job/farmer-registry-sanity --tail=3 2>/dev/null || echo "   (no sanity job log)"

echo "== dashboard API (delivered)"
bash ci/dashboard/verify-prod.sh

# Its own release, after the registry whose dashboard API it reads: ci/deploy/dashboard-ui-prod.json.
bash ci/deploy/deploy-prod-dashboard-ui.sh
