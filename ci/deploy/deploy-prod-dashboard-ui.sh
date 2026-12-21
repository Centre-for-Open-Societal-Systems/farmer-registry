#!/usr/bin/env bash
# Deliver the Farmer dashboard UI to prod (ATI oan-cluster): release farmer-registry-dashboard, namespace farmer.
# Run by ci/deploy/deploy-prod.sh after the registry (whose dashboardApi it reads), so only through the gated operator
# actions prod-dry-run / prod-deploy on main:
#
#   KUBECONFIG=<prod kubeconfig> ci/deploy/deploy-prod-dashboard-ui.sh            # install or upgrade, then verify
#   KUBECONFIG=<prod kubeconfig> DRY_RUN=1 ci/deploy/deploy-prod-dashboard-ui.sh  # server dry run, nothing applied
#
# ci/deploy/dashboard-ui-prod.json decides: enabled=false changes nothing on the cluster. Enabled, it needs the
# dashboard API pin enabled too. Chart: the one staging runs, from oan-helm at a pinned commit, checked against its
# sha256. Values: helm/environments/prod/farmer-dashboard.yaml, then the image layer from the pin (last). Before Helm
# changes anything the render is checked: oan-helm's hosts-check (every web address <name>-oan.<baseDomain>) and
# dashboard_ui_prod.py check-render (the pinned digest in every container, ATI's IAM, Gateway, no default grants).
# helm upgrade --install --reset-values --atomic: git is the only source of the values; the chart's post-upgrade
# smoke hook makes a real authorized chart call with the dashboard's service credentials, so a dashboard that cannot
# read charts rolls back. ci/dashboard/verify-prod-ui.sh then checks what runs.
set -euo pipefail
: "${KUBECONFIG:?bind the prod kubeconfig (Jenkins credential prod-farmer-kubeconfig)}"
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export DELIVERY_ENVIRONMENT=prod
release=farmer-registry-dashboard
ns=farmer
HELM_IMAGE=${HELM_IMAGE:-alpine/helm:3.19.0}
work=$(mktemp -d "$PWD/.prod-dashboard-ui.XXXXXX")
trap 'rm -rf "$work"' EXIT

helm() {
  docker run --rm --network host -u "$(id -u):$(id -g)" -e HOME=/tmp -e KUBECONFIG=/kubeconfig \
    -v "$KUBECONFIG:/kubeconfig:ro" -v "$PWD:$PWD" -w "$PWD" "$HELM_IMAGE" "$@"
}
fetch() {  # fetch <url> <sha256> <path>
  curl -fsSL --retry 3 -o "$3" "$1"
  [ "$(sha256sum "$3" | cut -d' ' -f1)" = "$2" ] || { echo "STOP: $1 does not match its pinned sha256" >&2; exit 1; }
}

echo "== dashboard UI pin"
python3 ci/deploy/dashboard_ui_prod.py check
if [ "$(python3 ci/deploy/dashboard_ui_prod.py enabled)" != true ]; then
  echo "   nothing to deliver; release $release on prod left as it is"
  exit 0
fi

python3 - "$KUBECONFIG" "${KUBECONFIG_CREDENTIAL:-prod-farmer-kubeconfig}" <<'EOF'
import sys
import yaml
sys.path.insert(0, 'ci')
from environments import validate_cluster
with open(sys.argv[1], encoding='utf-8') as config:
    validate_cluster('prod', sys.argv[2], yaml.safe_load(config))
EOF

echo "== chart"
read -r url sha version < <(python3 ci/deploy/dashboard_ui_prod.py chart)
chart="$work/farmer-registry-dashboard-$version.tgz"
fetch "$url" "$sha" "$chart"
echo "   $url (sha256 ok)"

echo "== values"
mkdir -p "$work/values" "$work/install"
python3 ci/deploy/dashboard_ui_prod.py values "$work/values/image.yaml"
flags=(-f helm/environments/prod/farmer-dashboard.yaml -f "$work/values/image.yaml")
echo "   helm/environments/prod/farmer-dashboard.yaml"
echo "   ci/deploy/dashboard-ui-prod.json (image)"

echo "== render"
helm template "$release" "$chart" -n "$ns" "${flags[@]}" > "$work/render.yaml"
# oan-helm's hosts check, with ATI's domain file, both from the commit the registry's prod values come from.
commit=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['values']['commit'])" ci/deploy/oan-chart-prod.json)
read -r domain_url domain_sha < <(python3 ci/deploy/oan_chart.py values-files prod | tr -d '\r' | head -1)
case "$domain_url" in */environments/ati/values/domain.yaml) ;; *) echo "STOP: first prod values file is not domain.yaml" >&2; exit 1 ;; esac
fetch "$domain_url" "$domain_sha" "$work/values/domain.yaml"
curl -fsSL --retry 3 -o "$work/install/hosts-check.sh" \
  "https://raw.githubusercontent.com/Centre-for-Open-Societal-Systems/oan-helm/$commit/environments/ati/install/hosts-check.sh"
sh "$work/install/hosts-check.sh" < "$work/render.yaml"
python3 ci/deploy/dashboard_ui_prod.py check-render "$work/render.yaml"

if [ "${DRY_RUN:-0}" = 1 ]; then
  echo "== dashboard UI dry run (nothing applied)"
  helm upgrade --install "$release" "$chart" -n "$ns" "${flags[@]}" --reset-values --dry-run=server --hide-secret \
    | awk '/^kind: /{k=$2} /^  name: /{if(k){print k, $2; k=""}}' | sort | uniq -c | sort -k2
  exit 0
fi

echo "== install or upgrade $release ($version)"
helm upgrade --install "$release" "$chart" -n "$ns" "${flags[@]}" --reset-values --atomic --wait --timeout 15m
helm history "$release" -n "$ns" --max 2

echo "== dashboard UI (delivered)"
bash ci/dashboard/verify-prod-ui.sh
