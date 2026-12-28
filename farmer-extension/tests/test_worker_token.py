from openg2p_registry_farmer_extension.ingestion_pipeline import worker_token


def test_service_token_uses_partner_prefix_in_partner_api(monkeypatch):
    monkeypatch.setenv("REGISTRY_PARTNER_API_AWE_ENABLED", "true")
    monkeypatch.setenv("REGISTRY_CELERY_WORKERS_AWE_ENABLED", "true")

    assert worker_token._awe_prefix() == "REGISTRY_PARTNER_API_AWE_"


def test_service_token_uses_worker_prefix_in_celery(monkeypatch):
    monkeypatch.delenv("REGISTRY_PARTNER_API_AWE_ENABLED", raising=False)
    monkeypatch.setenv("REGISTRY_CELERY_WORKERS_AWE_ENABLED", "true")

    assert worker_token._awe_prefix() == "REGISTRY_CELERY_WORKERS_AWE_"
