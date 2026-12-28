# OAN Farmer Registry

OpenAgriNet (OAN) application developed in OAN repositories. This chart reuses the pinned OpenG2P registry platform.

| Source | GitHub repository |
| --- | --- |
| OAN application | [farmer-registry](https://github.com/Centre-for-Open-Societal-Systems/farmer-registry) |
| OAN Helm sources | [oan-helm](https://github.com/Centre-for-Open-Societal-Systems/oan-helm/tree/main/charts/openg2p-farmer-registry) |
| OAN dashboard component | [farmer-registry-dashboard-api](https://github.com/Centre-for-Open-Societal-Systems/farmer-registry-dashboard-api) |
| OAN dashboard component | [oan_farmerregistry_dashboard](https://github.com/Centre-for-Open-Societal-Systems/oan_farmerregistry_dashboard) |

The Helm chart name retains its `openg2p-` prefix to preserve the existing release
and resource names. It does not identify the application source owner. The
OpenG2P dependency repository contains reused platform templates; application
images and provenance are configured by this OAN chart.

Use chart version **1.0.0-dev.5** and upgrade the current release in its current
namespace. Review private values, image digests and namespace-local Secret
references before applying changes. Optional dashboard components remain at
their explicit enablement settings; DA workloads await verified images/config.

See [included services](https://github.com/Centre-for-Open-Societal-Systems/oan-helm/blob/main/docs/service-catalog.md),
[readiness](https://github.com/Centre-for-Open-Societal-Systems/oan-helm/blob/main/docs/readiness.md) and
[Rancher instructions](https://github.com/Centre-for-Open-Societal-Systems/oan-helm/blob/main/docs/rancher-dev.md).

Use a domain such as `example.org` in local examples. The target environment
must provide matching DNS, TLS, and an Istio Gateway before installation.
See the service onboarding and enablement guide in `docs/service-onboarding.md`.

## Approval workflow prerequisites

AWE policy data is loaded by db-seed on every installation. A fresh install does
not create the approvers `alex.carter` and `nina.patel`; an administrator must
create them in the `staff` realm, grant the needed AWE roles and policy tasks,
and issue secure credentials. Partner API and the Celery worker need the
Keycloak client credentials in the Secret referenced by `global.authClientSecret`
and a working token endpoint. The chart leaves demo-user passwords empty and does not supply
credentials for the approver accounts.
