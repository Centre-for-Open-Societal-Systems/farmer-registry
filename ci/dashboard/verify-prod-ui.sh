#!/usr/bin/env bash
# After the dashboard UI upgrade on prod: prove prod runs the image ci/deploy/dashboard-ui-prod.json pins, and that it
# answers as prod should. Run by ci/deploy/deploy-prod-dashboard-ui.sh; fails the build otherwise.
#
#   - Deployment farmer-registry-dashboard rolled out, its image is the pinned repository:tag@digest, and every ready
#     pod pulled that digest (imageID), so a node cache or a mutable tag cannot stand in for it;
#   - inside the pod and through its ClusterIP Service, as a browser on the public host would ask (x-forwarded-host):
#     /api/health 200, an anonymous API call 401, and an anonymous page a redirect to the IAM login.
#   The authorized chart call is the chart's own smoke hook, which ran inside the --atomic upgrade.
#
# Env: KUBECONFIG (prod), HELM_NAMESPACE (default farmer).
set -euo pipefail
: "${KUBECONFIG:?bind the prod kubeconfig}"
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ns=${HELM_NAMESPACE:-farmer}
name=farmer-registry-dashboard
work=$(mktemp -d "$PWD/.dashboard-ui-verify.XXXXXX")
trap 'rm -rf "$work"' EXIT

[ "$(python3 ci/deploy/dashboard_ui_prod.py enabled)" = true ] || { echo "   dashboard UI not pinned for prod"; exit 0; }
kubectl -n "$ns" rollout status "deployment/$name" --timeout=5m
kubectl -n "$ns" get deployment "$name" -o json > "$work/deployment.json"
kubectl -n "$ns" get pods -l "app.kubernetes.io/name=$name,app.kubernetes.io/instance=$name" -o json > "$work/pods.json"
python3 ci/deploy/dashboard_ui_prod.py check-live "$work/deployment.json" "$work/pods.json"

host=$(python3 -c "import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))['host'])" helm/environments/prod/farmer-dashboard.yaml)
# The image has node and no curl. Both addresses: the pod itself and the Service the gateway routes to.
kubectl -n "$ns" exec "deployment/$name" -c dashboard -- node -e '
const host = process.argv[1]
const bases = ["http://127.0.0.1:3000", "http://" + process.argv[2] + "." + process.argv[3] + ".svc.cluster.local"]
const ask = (url) => fetch(url, { redirect: "manual", headers: { "x-forwarded-host": host, "x-forwarded-proto": "https" } })
;(async () => {
  let failed = false
  for (const base of bases) {
    const health = (await ask(base + "/api/health")).status
    const api = (await ask(base + "/api/farmerKpis")).status
    const page = await ask(base + "/")
    const login = page.status >= 300 && page.status < 400 && (page.headers.get("location") || "").includes("/api/auth/login")
    const ok = health === 200 && api === 401 && login
    failed ||= !ok
    console.log(`   ${base} /api/health ${health}, anonymous API ${api}, anonymous page ${page.status} -> ${page.headers.get("location")} ${ok ? "ok" : "WRONG (want 200, 401, login redirect)"}`)
  }
  process.exit(failed ? 1 : 0)
})().catch((error) => { console.error(error); process.exit(1) })
' "$host" "$name" "$ns"
echo "PASS: dashboard UI delivered as pinned, healthy, and closed to anonymous visitors"
