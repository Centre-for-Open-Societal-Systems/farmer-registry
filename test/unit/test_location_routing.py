"""Dev Location reads use reviewed routes and service bindings."""
import copy

import pytest

from test_jenkins_deployment import ECR, TAG, deployment, release  # noqa: F401,F811  pytest fixture


def test_prepare_applies_reviewed_dev_routes_and_service_binding(release):  # noqa: F811
    reference = {"secretKeyRef": {"name": "existing-client", "key": "client_secret"}}
    values = {"global": {"registryHostname": "farmer-registry.development.oanstaging.com"},
              "registry": {"staffApi": {"envVars": {
                  "REGISTRY_STAFF_PORTAL_API_MASTER_DATA_API_URL": "http://wrong-namespace",
                  "REGISTRY_STAFF_PORTAL_API_MASTER_DATA_CLIENT_ID": "existing-client"},
                  "envVarsFrom": {"REGISTRY_STAFF_PORTAL_API_MASTER_DATA_CLIENT_SECRET": reference,
                                  "REGISTRY_STAFF_PORTAL_API_DB_PASSWORD": {"secretKeyRef": {"name": "config-db", "key": "password"}}}}}}
    previous = copy.deepcopy(values)
    prepared = deployment.prepare(values, release[0], ECR, TAG)
    staff = prepared["registry"]["staffApi"]
    assert staff["envVars"]["REGISTRY_STAFF_PORTAL_API_MASTER_DATA_API_URL"] == "http://commons-services-master-data-api.commons.svc.cluster.local"
    assert staff["envVars"]["REGISTRY_STAFF_PORTAL_API_MASTER_DATA_TOKEN_URL"].startswith("https://keycloak.development.oanstaging.com/")
    assert staff["envVars"]["REGISTRY_STAFF_PORTAL_API_MASTER_DATA_CLIENT_ID"] == "farmer-registry-staff-portal"
    assert staff["envVarsFrom"]["REGISTRY_STAFF_PORTAL_API_MASTER_DATA_CLIENT_SECRET"] == {
        "secretKeyRef": {"name": "farmer-registry-staff-portal", "key": "client_secret", "optional": False}}
    # The manifest is a validation baseline and cannot replace configured Secret references.
    assert staff['envVarsFrom']['REGISTRY_STAFF_PORTAL_API_DB_PASSWORD'] == {
        'secretKeyRef': {'name': 'config-db', 'key': 'password'}}
    assert values == previous
    assert "keycloakBaseUrl" not in prepared["global"]
    assert deployment.location_overlay("staging-legacy") == {}
    staged = deployment.location_overlay("staging")
    assert staged["global"]["masterDataTokenUrl"] == "https://keycloak.qa.oanstaging.com/realms/staff/protocol/openid-connect/token"
    assert "development" not in str(staged)


def test_guard_allows_only_reviewed_dev_route_changes(release):  # noqa: F811
    before, after = release
    entry = {"name": "REGISTRY_STAFF_PORTAL_API_MASTER_DATA_API_URL", "value": "http://old"}
    deployment.pod(before[0])["containers"][0]["env"].append(entry)
    deployment.validate(before, after, ECR, TAG)
    changed = deployment.pod(after[0])["containers"][0]["env"]
    next(e for e in changed if e["name"] == entry["name"])["value"] = "http://unreviewed"
    with pytest.raises(ValueError, match="environment/Secret reference changed"):
        deployment.validate(before, after, ECR, TAG)


def test_missing_ui_route_is_rejected(release):  # noqa: F811
    before, after = release
    ui = next(d for d in after if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-staff-portal-ui"))
    deployment.pod(ui)["containers"][0]["env"] = []
    with pytest.raises(ValueError, match="Master Data routing was not rendered"):
        deployment.validate(before, after, ECR, TAG)


@pytest.mark.parametrize("failure", ["missing", "wrong"])
def test_dev_promotion_requires_approved_service_binding(release, failure):  # noqa: F811
    before, after = release
    env = deployment.pod(after[0])["containers"][0]["env"]
    name = "REGISTRY_STAFF_PORTAL_API_MASTER_DATA_CLIENT_SECRET"
    if failure == "missing":
        env[:] = [entry for entry in env if entry["name"] != name]
    else:
        next(entry for entry in env if entry["name"] == name)["valueFrom"]["secretKeyRef"]["optional"] = True
    with pytest.raises(ValueError, match="Master Data credentials were not rendered"):
        deployment.validate(before, after, ECR, TAG)


def test_dev_staff_ui_allows_the_location_map_hosts():
    env = deployment.location_env("staff-portal-ui")
    assert "https://tile.openstreetmap.org" in env["CSP_SRC_IMG"].split()
    assert "https://garage.{{ .Values.global.baseDomain }}:443" in env["CSP_SRC_IMG"]
    assert "https://api.open-meteo.com" in env["CSP_SRC_CONNECT"].split()


def test_dev_object_store_host_is_garage_and_csp_allows_it(release):  # noqa: F811
    host = "garage.development.oanstaging.com"
    values = {"global": {"baseDomain": "development.oanstaging.com",
                         "registryHostname": "farmer-registry.development.oanstaging.com",
                         "s3ServiceName": "garage.development.oanstaging.com"}}
    prepared = deployment.prepare(values, release[0], ECR, TAG)
    assert prepared["global"]["s3ServiceName"] == "garage.{{ .Values.global.baseDomain }}"
    assert "https://garage.{{ .Values.global.baseDomain }}:443" in \
        deployment.location_env("staff-portal-ui")["CSP_SRC_IMG"]
    assert deployment.object_store_env("staff-portal-api", base_domain="development.oanstaging.com") == {
        "REGISTRY_STAFF_PORTAL_API_S3_ENDPOINT": host + ":443"}
    assert deployment.object_store_env("staff-portal-ui") == {}
    assert deployment.object_store_overlay("staging-legacy") == {}


def test_saved_per_workload_endpoint_is_replaced_by_the_garage_host(release):  # noqa: F811
    host = "garage.development.oanstaging.com"
    values = {"global": {"baseDomain": "development.oanstaging.com",
                          "registryHostname": "farmer-registry.development.oanstaging.com"},
              "registry": {"staffApi": {"envVars": {"REGISTRY_STAFF_PORTAL_API_S3_ENDPOINT": "legacy-object-store.example.org"}},
                           "celeryWorker": {"envVarsFrom": {"REGISTRY_CELERY_WORKERS_S3_ENDPOINT": None}}}}
    prepared = deployment.prepare(values, release[0], ECR, TAG)
    assert prepared["registry"]["staffApi"]["envVars"]["REGISTRY_STAFF_PORTAL_API_S3_ENDPOINT"] == host + ":443"
    assert prepared["registry"]["partnerApi"]["envVars"]["REGISTRY_PARTNER_API_S3_ENDPOINT"] == host + ":443"
    assert prepared["registry"]["celeryWorker"]["envVars"]["REGISTRY_CELERY_WORKERS_S3_ENDPOINT"] == host + ":443"
    assert "REGISTRY_CELERY_WORKERS_S3_ENDPOINT" not in prepared["registry"]["celeryWorker"]["envVarsFrom"]


def test_guard_allows_only_the_reviewed_object_store_host(release, monkeypatch):  # noqa: F811
    monkeypatch.setattr(deployment, "validate_notifications", lambda new, values: None)
    before, after = release
    name = "REGISTRY_STAFF_PORTAL_API_S3_ENDPOINT"
    staff_before = next(d for d in before if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-staff-portal-api"))
    staff_after = next(d for d in after if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-staff-portal-api"))
    deployment.pod(staff_before)["containers"][0]["env"].append({"name": name, "value": "legacy-object-store.example.org"})
    env = deployment.pod(staff_after)["containers"][0]["env"]
    env[:] = [e for e in env if e["name"] != name] + [{"name": name, "value": "garage.development.oanstaging.com:443"}]
    for suffix, endpoint_name in (("partner-api", "REGISTRY_PARTNER_API_S3_ENDPOINT"),
                                  ("celery-worker", "REGISTRY_CELERY_WORKERS_S3_ENDPOINT")):
        workload = next(d for d in after if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-" + suffix))
        endpoint_env = deployment.pod(workload)["containers"][0]["env"]
        endpoint_env[:] = [e for e in endpoint_env if e["name"] != endpoint_name]
        endpoint_env.append({"name": endpoint_name, "value": "garage.development.oanstaging.com:443"})
    notification_values = {
        "staffUi": {"NOTIFICATION_BACKEND_URL": "", "NOTIFICATION_WEBSOCKET_URL": ""},
        **{component: {"NOTIFICATION_ENABLED": False, "NOTIFICATION_PROVIDER_URL": ""}
           for component in ("staffApi", "partnerApi", "celeryWorker", "celeryBeat")},
    }
    values = {"global": {"baseDomain": "development.oanstaging.com"},
              "registry": {component: {"envVars": configured}
                           for component, configured in notification_values.items()}}
    deployment.validate(before, after, ECR, TAG, values=values)
    env[-1]["value"] = "unreviewed.example.org"
    with pytest.raises(ValueError):
        deployment.validate(before, after, ECR, TAG)


@pytest.mark.parametrize("name, previous, new, allowed", [
    ("X_MINIO_ENDPOINT", {"value": "garage.example.org"}, {"X_S3_ENDPOINT": {"value": "garage.example.org:443"}}, True),
    ("X_MINIO_ENDPOINT", {"value": "garage.example.org"}, {"X_S3_ENDPOINT": {"value": "other.example.org:443"}}, False),
    ("X_MINIO_SECRET_KEY", {"valueFrom": "a"}, {"X_S3_SECRET_KEY": {"valueFrom": "a"}}, True),
    ("X_MINIO_SECRET_KEY", {"valueFrom": "a"}, {"X_S3_SECRET_KEY": {"valueFrom": "b"}}, False),
    ("X_MINIO_SECRET_KEY", {"valueFrom": "a"}, {}, False),
    ("X_MASTER_DATA_DB_HOSTNAME", {"value": "db"}, {"X_MASTER_DATA_READ_MODE": {"value": "api"}}, True),
    ("X_MASTER_DATA_DB_HOSTNAME", {"value": "db"}, {"X_MASTER_DATA_READ_MODE": {"value": "db"}}, False),
])
def test_only_the_platform_s_reviewed_renames_leave_an_installed_setting(name, previous, new, allowed):
    new = {key: {"name": key, **entry} for key, entry in new.items()}
    assert deployment.renamed_by_platform(name, {"name": name, **previous}, new) is allowed
