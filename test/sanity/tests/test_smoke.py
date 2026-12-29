import pytest

# Liveness + wiring for the Farmer Registry partner-api (the PEP). No auth, no
# data created — runs on every install/upgrade.
#
# Overlays the platform suite's test_smoke.py to name both DCI search routes.
# Platform 1.3 serves them under /dci/registry (1.2 served them under /dci).


@pytest.mark.smoke
def test_partner_ping(partner_client):
    r = partner_client.get("/ping")
    assert r.status_code == 200, r.text


@pytest.mark.smoke
def test_openapi_has_dci_search(partner_client):
    r = partner_client.get("/openapi.json")
    assert r.status_code == 200, r.text
    paths = r.json().get("paths", {})
    missing = [route for route in ("/dci/registry/sync/search", "/dci/registry/async/search") if route not in paths]
    assert not missing, f"DCI search routes {missing} not found in openapi paths: {sorted(paths)[:20]}"
