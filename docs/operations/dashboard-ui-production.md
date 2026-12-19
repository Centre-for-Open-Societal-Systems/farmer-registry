# Farmer dashboard UI on prod (ATI)

The dashboard UI is its own release: `farmer-registry-dashboard` in namespace `farmer`, from the chart staging runs
(oan-helm `repository/farmer-registry-dashboard-<version>.tgz`). Prod gets it only through the gated operator job,
never from a merge. The image comes from `main` of
[oan_farmerregistry_dashboard](https://github.com/Centre-for-Open-Societal-Systems/oan_farmerregistry_dashboard).
It is the exact digest UAT (staging) ran, copied and never rebuilt. Its only data source is the dashboard API
([dashboard API on prod](dashboard-api-production.md)), so the UI is enabled only after that API.

```
oan_farmerregistry_dashboard develop ──PR──▶ staging ──PR (merge commit)──▶ main   (its ci/check_promotion.sh:
                                                │                             │     main's tree = a staging tree)
   staging release farmer-registry-dashboard: UAT runs image D (label revision = R)
                                                                              │
operator job, branch staging: dashboard-ui-promote-main ──────────────────────┘
   tree(R) == tree(main head)?  →  ECR eoan/farmer-registry/dashboard-ui:main-<main12> = D (same digest)
   →  promotion/dashboard-ui-prod.json (archived)
                                  │
farmer-registry PRs develop → staging → main: commit it as ci/deploy/dashboard-ui-prod.json
                                  │
operator job, branch main: prod-dry-run, then prod-deploy  (admin approval)
   registry (with the dashboard API) first, then: render check → helm upgrade --install --atomic
   (the chart's smoke hook makes an authorized chart call) → pods run D, /api/health 200, anonymous API 401,
   anonymous page → IAM login
```

## Pieces

| File | Role |
|---|---|
| `ci/deploy/dashboard-ui-prod.json` | The prod pin. Always: the chart, by oan-helm commit URL and sha256. `enabled: false` (today) delivers nothing and leaves the cluster as it is. When enabled it names the image by `repository`, `tag: main-<commit12>` and `digest`, plus `sourceCommit`/`sourceTree` (dashboard main), `builtFrom` (the image's revision label) and `promotedFrom` (the staging image by digest). |
| `ci/deploy/dashboard_ui_prod.py` | Validates the pin (and that the dashboard API pin is enabled when the UI is), writes the image layer, and checks the render (`check-render`) and the live pods (`check-live`). |
| `helm/environments/prod/farmer-dashboard.yaml` | ATI's values: `farmer-registry-dashboard-oan.ati.gov.et`, `staff-iam-oan`, cookie domain `.ati.gov.et`, Gateway `istio-system/oan`, `ecr-creds` (no ECR refresh jobs: ATI's nodes have no AWS identity), Master Data in `commons`, and no default role grants. |
| `ci/dashboard/promote-ui-main.sh` | Operator action `dashboard-ui-promote-main` (on `staging`). It reads what staging runs, proves `main` holds that code and copies the digest to the immutable `main-<commit12>` tag. Then it proposes the pin. It changes no cluster. |
| `ci/pipelines/dashboard-ui-promote.groovy` | Jenkins stage for that action: an `oan-ci-deploy` agent with `staging-farmer-kubeconfig` and `aws-ecr-creds`. It archives the proposed pin. |
| `ci/deploy/deploy-prod-dashboard-ui.sh` | Run by `ci/deploy/deploy-prod.sh` after the registry (and in `prod-dry-run`, as a server dry run). It fetches the chart by sha256, renders it with the prod values and the image layer, and runs oan-helm's hosts check and `check-render`. Then `helm upgrade --install --reset-values --atomic`, and `verify-prod-ui.sh`. |
| `ci/dashboard/verify-prod-ui.sh` | After the upgrade: rollout complete, the Deployment image is the pinned `repository:tag@digest`, and every ready pod's `imageID` has that digest. In the pod and through the Service, asked as the public host: `/api/health` 200, an anonymous API call 401, and an anonymous page redirected to the IAM login. |
| `ci/validation/check_prod_pin.sh` | Runs on every PR (GitHub `chart` job). It fetches the UI chart by sha256 and, when the pin is enabled, renders and checks the release as prod-deploy would. |

`render check` refuses: any container (server, IAM setup, smoke) not on the pinned digest; a web address that is not
`<name>-oan.ati.gov.et`; IAM or cookie settings other than ATI's; a non-empty `GRANT_USERS`; a Gateway or ECR CronJob of
the release's own; or a route not on `istio-system/oan`.

## Run it

1. **Dashboard API first:** it must be enabled on prod ([dashboard API on prod](dashboard-api-production.md)).
2. **oan_farmerregistry_dashboard:** promote `develop` → `staging` → `main` by pull request, with merge commits. Its
   `main` checks refuse a `main` whose tree never ran on `staging`.
3. **UAT:** staging runs that code (release `farmer-registry-dashboard`, oan-helm
   `environments/staging/values/farmer-dashboard.yaml`). Accept it there with a signed-in Dashboard Viewer.
4. **Promote:** in the operator job, on branch `staging`, run `dashboard-ui-promote-main` (approval: `admin`). It
   stops when staging is not fully rolled out or runs several digests; the image has no
   `org.opencontainers.image.revision` label; `main` has code staging does not run; the tag `main-<commit12>` exists
   with another digest; or a copy would change the digest.
5. **Pin:** commit the archived `promotion/dashboard-ui-prod.json` as `ci/deploy/dashboard-ui-prod.json`. Take it
   `develop` → `staging` → `main` with reviews. `check_prod_pin.sh` renders it on every PR.
6. **Deliver:** on `main`, run `prod-dry-run`, then `prod-deploy`. The build fails if the render, the smoke hook, the
   pods or the HTTP checks differ from the pin.

## Before the first enable on ATI

- DNS: an A record `farmer-registry-dashboard-oan.ati.gov.et` → 10.1.165.53 (oan-helm `environments/ati/HOSTS.md`;
  it is not among the 32 names). ATI's `*.ati.gov.et` certificate covers it.
- Secret `commons-keycloak` in `farmer` (the IAM setup hook's Keycloak admin; `install/farmer-secrets.sh` copies it).
  The hook creates the `farmer-registry-dashboard` client, its `Dashboard Viewer` role and the IAM tile, and the
  `charts:read` grant for its service account. Nobody gets the viewer role from a deploy: grant it in IAM.
- `ecr-creds` in `farmer` must reach `eoan/farmer-registry/dashboard-ui` (ati-platform's ECR refresh, `ECR-PULL.md`).
- Master Data's public geography catalogue on ATI (`commons-services-master-data-api.commons`): the map and filters
  need it.
- The staging image must carry the `org.opencontainers.image.revision` label. An image delivered by hand without it
  stops the promotion: deliver the dashboard through the farmer-registry staging build first.

## Rollback

`helm --atomic` restores the previous revision (or removes a first install) when the upgrade or its smoke hook fails.
When the upgrade succeeds but `verify-prod-ui.sh` fails, the build fails and nothing rolls back automatically:

- run `helm rollback farmer-registry-dashboard <previous revision> -n farmer --wait`; or
- set the pin back (the previous digest) through a PR, then run `prod-deploy` again.

`enabled: false` does not uninstall the release: it stops delivering it. The UI holds no data, so removal is
`helm uninstall farmer-registry-dashboard -n farmer` by an operator.
