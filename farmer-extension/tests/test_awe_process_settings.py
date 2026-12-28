"""Prove AWE settings use the prefix configured by each platform process."""
import os
import subprocess
import sys

import pytest
import yaml

pytest.importorskip('openg2p_fastapi_common', reason='requires the registry-platform 1.3.2 test image')
pytest.importorskip('openg2p_registry_partner_api', reason='requires the registry-platform 1.3.2 test image')
pytest.importorskip('openg2p_registry_celery_worker', reason='requires the registry-platform 1.3.2 test image')


def test_process_settings_prefixes_reach_awe_helper():
    # The partner API and worker images do not hold the staff API, which this test image is built on.
    code = (
        'import importlib,json,os,sys; '
        'sys.modules["openg2p_registry_staff_api"]=None; '
        'from openg2p_fastapi_common.context import config_registry; '
        'from openg2p_registry_core.helpers.awe_config import get_awe_settings; '
        'sys.modules["openg2p_registry_extensions"]=importlib.import_module("openg2p_registry_farmer_extension"); '
        'config_registry.set([]); '
        'settings=importlib.import_module(os.environ["MODULE"]).Settings; settings.get_config(); '
        'awe=get_awe_settings(); '
        'print(json.dumps({k:getattr(awe,k) for k in ("awe_enabled","awe_base_url",'
        '"awe_default_callback_url","awe_callback_secret_id")}))'
    )
    values = {
        'AWE_ENABLED': 'true',
        'AWE_BASE_URL': 'https://awe.example.test',
        'AWE_DEFAULT_CALLBACK_URL': 'https://registry.example.test/awe/decision',
        'AWE_CALLBACK_SECRET_ID': 'farmer-registry',
    }
    cases = (
        ('openg2p_registry_partner_api.config', 'REGISTRY_PARTNER_API_', True),
        ('openg2p_registry_celery_worker.config', 'REGISTRY_CELERY_WORKERS_', True),
        ('openg2p_registry_partner_api.config', 'REGISTRY_CORE_', False),
        ('openg2p_registry_celery_worker.config', 'REGISTRY_CORE_', False),
    )
    for module, prefix, enabled in cases:
        env = os.environ.copy()
        env['MODULE'] = module
        env.update({prefix + key: value for key, value in values.items()})
        result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        actual = yaml.safe_load(result.stdout)
        assert actual['awe_enabled'] is enabled
        if enabled:
            assert actual['awe_base_url'] == values['AWE_BASE_URL']
            assert actual['awe_default_callback_url'] == values['AWE_DEFAULT_CALLBACK_URL']
            assert actual['awe_callback_secret_id'] == values['AWE_CALLBACK_SECRET_ID']
        else:
            assert actual['awe_base_url'] == 'http://localhost:8000'
            assert actual['awe_default_callback_url'] is None
            assert actual['awe_callback_secret_id'] is None
