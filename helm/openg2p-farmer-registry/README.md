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

Before installation, install Commons Base and Commons Services in the same namespace. They create the required `awe-db-user`, `commons-keycloak`, `commons-postgresql`, `commons-s3`, `commons-services-superset-config`, `commons-services-superset-env`, and `superset-db-user` Secrets. Their keys are respectively `username/password`, Keycloak database credentials, PostgreSQL credentials, S3 access/secret keys, Superset config values, Superset environment values, and `username/password`.

Optional Secrets are `commons-novu` (Commons Base), `commons-services-staff-portal` and `staff-portal` (Commons Services), and `<release>-odk-credentials` (ODK operator, only when ODK is enabled). The registry chart itself creates `<release>-staff-portal`, `<release>-awe-callback-hmac`, and `<release>-dci-signing`.

Use a domain such as `example.org` in local examples. The target environment
must provide matching DNS, TLS, and an Istio Gateway before installation.
See the service onboarding and enablement guide in `docs/service-onboarding.md`.

## Registrant authentication (Fayda through eSignet)

`registrantAuth` configures core's registrant authentication for the farmer
register from values: a post-install/post-upgrade hook writes the provider row
in this registry's database and the shared `oan-registry-intake` OIDC client in
eSignet's database, adding this registry's Staff API callback to the client's
redirect URIs. The client's RSA key is generated into the `registrantAuth.keySecret`
Secret the first time and reused afterwards; it never appears in values, logs or
Git. Set `esignetBaseUrl` (the public eSignet URL) and `callbackUrl`
(`https://<staff api host>/registrant-auth/callback`) per environment. The
register must have `requires_registrant_authentication` set in its metadata, which
the OAN seed does. See `docs/registry-esignet-onboarding.md`.

## DCI response signing

`dciSigning` gives the partner API a stable RSA key for signing its DCI search
responses, which consuming registries (Crop Sown's Farmer reference) pin. A
pre-install/pre-upgrade hook generates the key the first time into the
`dciSigning.keySecret` Secret (`signing.p12`, `password`, `public-key.pem`,
`kid`) and reuses it afterwards; the private key never appears in values, logs
or Git. The public key is printed in the hook log and published in ConfigMap
`<release>-dci-signing-public`. Mount the Secret on the partner API and set
`REGISTRY_PARTNER_API_CRYPTO_SIGNING_KEY_PATH` (the bundle),
`REGISTRY_PARTNER_API_CRYPTO_SIGNING_KEY_PASSWORD` (from the Secret) and
`REGISTRY_PARTNER_API_CRYPTO_SIGNING_KEY_KID` (`dciSigning.kid`) through
`registry.partnerApi` per environment.

## Approval workflow prerequisites

AWE is enabled for registry change requests. Before approving changes on a fresh
installation, an administrator must provision the Keycloak client named by
`global.authClientId`, keep its `client_secret` in the Secret named by
`global.authClientSecret`. Partner API uses the Master Data client's configured
credentials and token endpoint; the worker uses its own AWE-prefixed client
settings. The chart's db-seed job loads the approval
policies, but it does not create approver accounts. An administrator must create
`alex.carter` and `nina.patel` in the `staff` realm, assign the required AWE
roles and policy tasks, and arrange secure credentials for each user. The chart
leaves platform demo-user passwords empty; it does not set an initial or
permanent password for these accounts.
