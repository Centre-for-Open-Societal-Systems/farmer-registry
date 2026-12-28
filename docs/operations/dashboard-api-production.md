# Farmer dashboard API on prod (ATI)

The dashboard API is `dashboardApi` of the Farmer chart (release `farmer-registry`, namespace `farmer`). Prod gets it
only through the gated operator job, never from a merge. The image comes from `main` of
[farmer-registry-dashboard-api](https://github.com/Centre-for-Open-Societal-Systems/farmer-registry-dashboard-api).
It is the exact digest UAT (staging) ran, copied and never rebuilt.

```
dashboard-api develop ──PR──▶ staging ──PR (merge commit)──▶ main
                                  │                              │
   farmer-registry staging build: UAT runs image D (label revision = R)
                                                                 │
operator job, branch staging: dashboard-api-promote-main ────────┘
   tree(R) == tree(main head)?  →  ECR eoan/farmer-registry/dashboard-api:main-<main12> = D (same digest)
   →  promotion/dashboard-api-prod.json (archived)
                                  │
farmer-registry PRs develop → staging → main: commit it as ci/deploy/dashboard-api-prod.json
                                  │
operator job, branch main: prod-dry-run, then prod-deploy  (admin approval)
   render check → helm upgrade --atomic → pods run D, /health 200, anonymous chart 401
```

## Pieces

| File | Role |
|---|---|
| `ci/deploy/dashboard-api-prod.json` | The prod pin. `enabled: false` keeps the API off on prod (the chart default today). When enabled it names the image by `repository`, `tag: main-<commit12>` and `digest`, plus `sourceCommit`/`sourceTree` (dashboard-api main), `builtFrom` (the image's revision label) and `promotedFrom` (the staging image by digest). |
| `ci/deploy/dashboard_api_prod.py` | Validates the pin, writes the values layer, and checks the render (`check-render`) and the live pods (`check-live`). |
| `ci/dashboard/promote-api-main.sh` | Operator action `dashboard-api-promote-main` (on `staging`). It reads what staging runs, proves `main` holds that code and copies the digest to the immutable `main-<commit12>` tag. Then it proposes the pin. It changes no cluster. |
| `ci/pipelines/dashboard-api-promote.groovy` | Jenkins stage for that action: an `oan-ci-deploy` agent with `staging-farmer-kubeconfig` and `aws-ecr-creds`. It archives the proposed pin. |
| `ci/deploy/deploy-prod.sh` | Adds the dashboard layer **last**, after every ATI and prod layer. It checks the render before the dry run or upgrade, then runs `ci/dashboard/verify-prod.sh` after the upgrade. |
| `ci/dashboard/verify-prod.sh` | After prod-deploy: rollout complete, the Deployment image is the pinned `repository@digest`, and every ready pod's `imageID` has that digest. `/health` answers 200 and an anonymous chart call answers 401, both in the pod and through the ClusterIP Service. |
| `ci/validation/check_prod_pin.sh` | Runs on every PR (GitHub `chart` job). It renders the prod pin with the dashboard layer and holds the API image to its own pin. |

## Prod settings

When enabled, the layer sets `dashboardApi.enabled`, the image and the same trust ATI already gives the Crop and
Livestock dashboard APIs:

| Setting | Value |
|---|---|
| `AUTH_ENABLED` | `true` |
| `AUTH_ISSUER` | `https://keycloak-oan.{{ .Values.global.baseDomain }}/realms/staff` |
| `AUTH_IAM_URL` | `https://staff-iam-oan.{{ .Values.global.baseDomain }}` |
| `AUTH_AUDIENCE` | `farmer-registry-dashboard-api` |
| `AUTH_ROLE` | `charts:read` |
| `virtualService.enabled` | `false`: ClusterIP only, the in-cluster dashboards BFF is the only client |

## Run it

1. **dashboard-api:** promote `develop` → `staging` → `main` by pull request, with merge commits. Its `main` checks
   refuse a `main` whose tree never ran on `staging`.
2. **UAT:** the farmer-registry staging delivery runs the dashboard API built from that staging code. Accept it there,
   including an authorized chart call through the dashboard UI.
3. **Promote:** in the operator job, on branch `staging`, run `dashboard-api-promote-main` (approval: `admin`). It
   stops when:
   - staging is not fully rolled out, or its pods run different digests;
   - the image has no `org.opencontainers.image.revision` label;
   - dashboard-api `main` has code that staging does not run;
   - the tag `main-<commit12>` exists with another digest;
   - a copy would change the digest.
4. **Pin:** commit the archived `promotion/dashboard-api-prod.json` as `ci/deploy/dashboard-api-prod.json`. Take it
   `develop` → `staging` → `main` with reviews. `check_prod_pin.sh` renders it on every PR.
5. **Deliver:** on `main`, run `prod-dry-run`, then `prod-deploy`. The build fails if the render, the pods or the HTTP
   checks differ from the pin.

## Before the first enable on ATI

- `farmer-registry-dashboard-api` must exist as a client in ATI's staff realm, with the `charts:read` role for the
  dashboards BFF's service account. Without it every chart answers 401 or 403. (In ATI the chart does not create it.)
- The reporting views `fr_rpt_farmer` and `fr_rpt_land` must exist (`analytics.reportingViews`, on by default).
- The `ati-prod-deploy` node pulls nothing itself. The cluster pulls the digest with the release's ECR pull secret.
  That secret must reach `eoan/farmer-registry/dashboard-api`.

## Rollback

`helm --atomic` restores the previous revision when the upgrade fails. When the upgrade succeeds but
`verify-prod.sh` fails, the build fails and nothing rolls back automatically. To roll back, either:

- run `helm rollback farmer-registry <previous revision> -n farmer --wait`; or
- set the pin back (the previous digest, or `enabled: false`) through a PR, then run `prod-deploy` again.

The API is read-only and owns no schema, so a rollback never involves the database.
