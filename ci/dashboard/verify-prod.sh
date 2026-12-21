#!/usr/bin/env bash
# After prod-deploy: prove prod runs the dashboard API ci/deploy/dashboard-api-prod.json pins, and that it answers as
# prod should. Run by ci/deploy/deploy-prod.sh after a successful upgrade; fails the build otherwise.
#
#   - Deployment farmer-registry-dashboard-api rolled out, its image is the pinned repository@digest, and every ready
#     pod pulled that digest (imageID), so a node cache or a mutable tag cannot stand in for it;
#   - inside the pod and through its ClusterIP Service: /health answers 200 (it runs SELECT 1 on the registry DB) and
#     an anonymous chart call answers 401 (authentication fails closed).
#   A disabled pin passes only when prod has no such Deployment.
#
# An authorized chart call needs a service-account token from ATI's staff realm, which this job does not hold; the
# dashboard UI's smoke hook does that call (docs/operations/dashboard-api-production.md).
#
# Env: KUBECONFIG (prod), HELM_NAMESPACE (default farmer).
set -euo pipefail
: "${KUBECONFIG:?bind the prod kubeconfig}"
ns=${HELM_NAMESPACE:-farmer}
name=farmer-registry-dashboard-api
work=$(mktemp -d "$PWD/.dashboard-verify.XXXXXX")
trap 'rm -rf "$work"' EXIT

enabled=$(python3 -c "import json; print(str(json.load(open('ci/deploy/dashboard-api-prod.json'))['enabled']).lower())")
if [ "$enabled" = true ]; then
  kubectl -n "$ns" rollout status "deployment/$name" --timeout=5m
fi
if kubectl -n "$ns" get deployment "$name" -o json > "$work/deployment.json" 2> "$work/error.txt"; then
  deployment="$work/deployment.json"
elif grep -q NotFound "$work/error.txt"; then
  deployment=-
else
  cat "$work/error.txt" >&2
  exit 1
fi
kubectl -n "$ns" get pods -l app.kubernetes.io/instance=farmer-registry,app.kubernetes.io/component=dashboard-api \
  -o json > "$work/pods.json"
python3 ci/deploy/dashboard_api_prod.py check-live "$deployment" "$work/pods.json"
[ "$enabled" = true ] || exit 0

# The image has python and no curl. Both addresses: the pod itself and the Service the dashboards BFF calls.
kubectl -n "$ns" exec "deployment/$name" -c dashboard-api -- python -c '
import sys, urllib.request, urllib.error
def status(url):
    try:
        return urllib.request.urlopen(url, timeout=10).status
    except urllib.error.HTTPError as error:
        return error.code
failed = False
for base in ("http://127.0.0.1:8000", "http://'"$name.$ns"'.svc.cluster.local"):
    health, anonymous = status(base + "/health"), status(base + "/api/v1/charts/farmerKpis")
    ok = health == 200 and anonymous == 401
    failed |= not ok
    print("   %s /health %s, anonymous chart %s %s" % (base, health, anonymous, "ok" if ok else "WRONG (want 200, 401)"))
sys.exit(1 if failed else 0)
'
echo "PASS: dashboard API delivered as pinned, healthy and closed to anonymous callers"
