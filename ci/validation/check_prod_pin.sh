#!/usr/bin/env bash
# What prod-deploy would install, checked without a cluster: the chart pinned in ci/deploy/oan-chart-prod.json and the
# ATI values it is installed with, fetched and rendered the way ci/deploy/deploy-prod.sh does. Run by the `chart` job of
# .github/workflows/checks.yml on every push and pull request, so a prod pin is proven before it reaches main.
#
#   bash ci/validation/check_prod_pin.sh                  # needs helm, curl, sha256sum and python3 with PyYAML
#   PYTHON="uv run --no-project --with pyyaml python" bash ci/validation/check_prod_pin.sh
#
# Stops when: an archive or values file differs from its pinned sha256; the chart's source annotations differ from the
# pin (oan_chart.py verify); lint or render fails; a web address is not <name>-oan.<baseDomain> (oan-helm's own check at
# the pinned commit); a staging or dev host is rendered; or a Farmer Registry image is not pinned by digest under the
# pinned chart version; or the dashboard API differs from ci/deploy/dashboard-api-prod.json (dashboard_api_prod.py);
# or the dashboard UI release differs from ci/deploy/dashboard-ui-prod.json (dashboard_ui_prod.py: its chart by sha256
# always; when enabled, its render with helm/environments/prod/farmer-dashboard.yaml, as deploy-prod-dashboard-ui.sh).
# Images of the OpenG2P platform subchart that are not pinned by digest are listed, not refused.
set -euo pipefail
export DELIVERY_ENVIRONMENT=prod
PY=${PYTHON:-python3}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fetch() {  # fetch <url> <sha256> <path>
  curl -fsSL --retry 3 -o "$3" "$1"
  [ "$(sha256sum "$3" | cut -d' ' -f1)" = "$2" ] || { echo "STOP: $1 does not match its pinned sha256" >&2; exit 1; }
}
field() { $PY -c "import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])" ci/deploy/oan-chart-prod.json "$1"; }

echo "== chart"
$PY ci/deploy/oan_chart.py require-deployable prod > /dev/null
version=$(field version)
chart="$work/openg2p-farmer-registry-$version.tgz"
fetch "$($PY ci/deploy/oan_chart.py url)" "$(field sha256)" "$chart"
$PY ci/deploy/oan_chart.py verify "$chart"
echo "   openg2p-farmer-registry $version"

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
done < <($PY ci/deploy/oan_chart.py values-files prod | tr -d '\r')
for layer in farmer-location farmer-dci-signing farmer-identity; do  # the order deploy-prod.sh applies them
  flags+=(-f "helm/environments/prod/$layer.yaml")
  echo "   helm/environments/prod/$layer.yaml"
done
# The dashboard API layer, last, as deploy-prod.sh adds it.
$PY ci/deploy/dashboard_api_prod.py check
$PY ci/deploy/dashboard_api_prod.py values "$work/values/dashboard-api.yaml"
flags+=(-f "$work/values/dashboard-api.yaml")
echo "   ci/deploy/dashboard-api-prod.json"

echo "== lint and render"
helm lint "$chart" "${flags[@]}" > "$work/lint.txt" || { cat "$work/lint.txt" >&2; exit 1; }
helm template farmer-registry "$chart" -n farmer "${flags[@]}" > "$work/render.yaml"
echo "   $(grep -c '^kind:' "$work/render.yaml") objects"

echo "== hosts"
commit=$($PY -c "import json,sys; print(json.load(open(sys.argv[1]))['values']['commit'])" ci/deploy/oan-chart-prod.json)
curl -fsSL --retry 3 -o "$work/install/hosts-check.sh" \
  "https://raw.githubusercontent.com/Centre-for-Open-Societal-Systems/oan-helm/$commit/environments/ati/install/hosts-check.sh"
cp "$work/values/1-domain.yaml" "$work/values/domain.yaml"
sh "$work/install/hosts-check.sh" < "$work/render.yaml"
if grep -noiE '[a-z0-9.-]*(oanstaging\.com|\.development\.)[a-z0-9.-]*' "$work/render.yaml"; then
  echo "STOP: the prod render names a staging or dev host" >&2
  exit 1
fi

echo "== dashboard API"
$PY ci/deploy/dashboard_api_prod.py check-render "$work/render.yaml"

echo "== images"
grep -oE 'image: *"?[^" ]+' "$work/render.yaml" | sed -E 's/^image: *"?//' | sort -u > "$work/images.txt"
farmer=$(grep '/eoan/farmer-registry/' "$work/images.txt" || true)
[ -n "$farmer" ] || { echo "STOP: no Farmer Registry image rendered" >&2; exit 1; }
# The dashboard API has its own version (promoted from dashboard-api main); check-render above held it to its pin.
bad=$(printf '%s\n' "$farmer" | grep -v '/eoan/farmer-registry/dashboard-api@sha256:' | grep -vE ":$version@sha256:[0-9a-f]{64}$" || true)
if [ -n "$bad" ]; then
  echo "STOP: Farmer Registry images not pinned by digest under $version:" >&2
  printf '   %s\n' $bad >&2
  exit 1
fi
printf '   pinned: %s\n' $farmer
others=$(grep -v '/eoan/farmer-registry/' "$work/images.txt" | grep -v '@sha256:' || true)
if [ -n "$others" ]; then
  echo "   WARNING: platform images not pinned by digest (OpenG2P subchart):"
  printf '     %s\n' $others
fi
echo "== dashboard UI (release farmer-registry-dashboard)"
$PY ci/deploy/dashboard_ui_prod.py check
read -r ui_url ui_sha ui_version < <($PY ci/deploy/dashboard_ui_prod.py chart | tr -d '\r')
fetch "$ui_url" "$ui_sha" "$work/farmer-registry-dashboard-$ui_version.tgz"
echo "   farmer-registry-dashboard $ui_version (sha256 ok)"
if [ "$($PY ci/deploy/dashboard_ui_prod.py enabled | tr -d '\r')" = true ]; then
  $PY ci/deploy/dashboard_ui_prod.py values "$work/values/dashboard-ui-image.yaml"
  helm template farmer-registry-dashboard "$work/farmer-registry-dashboard-$ui_version.tgz" -n farmer \
    -f helm/environments/prod/farmer-dashboard.yaml -f "$work/values/dashboard-ui-image.yaml" > "$work/render-ui.yaml"
  sh "$work/install/hosts-check.sh" < "$work/render-ui.yaml"
  $PY ci/deploy/dashboard_ui_prod.py check-render "$work/render-ui.yaml"
fi
echo "PASS: prod pin $version renders for ATI with pinned values and digest-pinned Farmer Registry images"
