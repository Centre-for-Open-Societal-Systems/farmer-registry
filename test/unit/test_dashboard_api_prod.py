"""The prod dashboard API pin: promoted from dashboard-api main by digest, checked in the render and on the pods."""
import copy
import datetime
import json
import re
from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ci/deploy'))
import dashboard_api_prod as prod  # noqa: E402

REGISTRY = '379220350808.dkr.ecr.ap-south-1.amazonaws.com'
DIGEST = 'sha256:' + 'a' * 64
MAIN = '1' * 40
TREE = '2' * 40
BUILT = '3' * 40
UAT = REGISTRY + '/eoan/farmer-registry/dashboard-api@' + DIGEST
NOW = datetime.datetime(2026, 12, 15, tzinfo=datetime.timezone.utc)


def enabled():
    return prod.write_pin(REGISTRY, DIGEST, MAIN, TREE, BUILT, UAT, now=NOW)


def render(pin, auth=None, image=None, extra=()):
    env = [{'name': 'DATABASE_URL', 'value': 'postgresql://u@h:5432/d'}]
    env += [{'name': k, 'value': v} for k, v in (auth or {
        'AUTH_ENABLED': 'true',
        'AUTH_ISSUER': 'https://keycloak-oan.ati.gov.et/realms/staff',
        'AUTH_IAM_URL': 'https://staff-iam-oan.ati.gov.et',
        'AUTH_AUDIENCE': 'farmer-registry-dashboard-api',
        'AUTH_ROLE': 'charts:read',
    }).items()]
    documents = [
        {'kind': 'Deployment', 'metadata': {'name': prod.DEPLOYMENT}, 'spec': {'template': {'spec': {'containers': [
            {'name': 'dashboard-api', 'image': image or prod.image_ref(pin), 'env': env}]}}}},
        {'kind': 'Service', 'metadata': {'name': prod.DEPLOYMENT}, 'spec': {'type': 'ClusterIP'}},
        *extra,
    ]
    return yaml.safe_dump_all(documents)


def live(pin, replicas=2, image_id=None, ready=True):
    deployment = {'spec': {'replicas': replicas, 'template': {'spec': {'containers': [
        {'name': 'dashboard-api', 'image': prod.image_ref(pin)}]}}},
        'status': {'updatedReplicas': replicas, 'readyReplicas': replicas}}
    pods = {'items': [{'metadata': {}, 'status': {'containerStatuses': [
        {'name': 'dashboard-api', 'ready': ready,
         'imageID': image_id or 'docker-pullable://' + prod.image_ref(pin)}]}} for _ in range(replicas)]}
    return deployment, pods


def test_the_committed_pin_is_valid():
    pin = prod.load()
    assert pin['sourceBranch'] == 'main'
    assert pin['sourceRepository'] == prod.SOURCE


def test_disabled_pin_renders_no_api_and_carries_no_image():
    pin = {'component': prod.COMPONENT, 'sourceRepository': prod.SOURCE, 'sourceBranch': 'main', 'enabled': False}
    assert prod.values(prod.validate(pin)) == {'dashboardApi': {'enabled': False}}
    with pytest.raises(prod.PinError):
        prod.validate(dict(pin, image={'repository': 'x', 'tag': 'y', 'digest': DIGEST}))
    assert 'disabled' in prod.check_render(pin, yaml.safe_dump({'kind': 'Service', 'metadata': {'name': 'x'}}))
    with pytest.raises(prod.PinError, match='disables'):
        prod.check_render(pin, render(enabled()))
    assert 'not deployed' in prod.check_live(pin, None, {'items': []})


def test_written_pin_is_main_tagged_and_keeps_the_uat_digest():
    pin = enabled()
    assert pin['image'] == {'repository': REGISTRY + '/eoan/farmer-registry/dashboard-api',
                            'tag': 'main-' + MAIN[:12], 'digest': DIGEST}
    assert pin['promotedFrom'] == {'environment': 'staging', 'image': UAT, 'observedAt': '2026-12-15T00:00:00Z'}
    assert json.loads(json.dumps(pin)) == pin


@pytest.mark.parametrize('change', [
    {'sourceBranch': 'staging'},
    {'sourceRepository': 'https://github.com/someone/fork.git'},
    {'sourceCommit': MAIN[:12]},
    {'builtFrom': 'not-a-commit'},
    {'enabled': 'yes'},
])
def test_pin_fields_are_strict(change):
    with pytest.raises(prod.PinError):
        prod.validate(dict(enabled(), **change))


@pytest.mark.parametrize('image', [
    {'repository': REGISTRY + '/openg2p/farmer-registry/dashboard-api', 'tag': 'main-' + MAIN[:12], 'digest': DIGEST},
    {'repository': 'docker.io/eoan/farmer-registry/dashboard-api', 'tag': 'main-' + MAIN[:12], 'digest': DIGEST},
    {'repository': REGISTRY + '/eoan/farmer-registry/dashboard-api', 'tag': 'latest', 'digest': DIGEST},
    {'repository': REGISTRY + '/eoan/farmer-registry/dashboard-api', 'tag': 'main-' + MAIN[:12], 'digest': 'sha256:abc'},
    {'repository': REGISTRY + '/eoan/farmer-registry/dashboard-api', 'tag': 'main-' + MAIN[:12]},
])
def test_only_the_eoan_main_image_by_digest_is_accepted(image):
    with pytest.raises(prod.PinError):
        prod.validate(dict(enabled(), image=image))


def test_promotion_never_changes_the_digest():
    pin = enabled()
    pin['promotedFrom'] = dict(pin['promotedFrom'], image=REGISTRY + '/openg2p/farmer-registry/dashboard-api@sha256:' + 'b' * 64)
    with pytest.raises(prod.PinError, match='never rebuilds'):
        prod.validate(pin)


def test_values_layer_pins_the_image_and_prod_trust_without_a_route():
    layer = prod.values(enabled())['dashboardApi']
    assert layer['enabled'] is True and layer['image']['digest'] == DIGEST
    assert layer['env']['AUTH_ENABLED'] == 'true' and layer['env']['AUTH_AUDIENCE'] == prod.COMPONENT
    assert layer['virtualService'] == {'enabled': False}


def test_render_with_the_pinned_image_and_auth_passes():
    assert 'prod auth' in prod.check_render(enabled(), render(enabled()))


@pytest.mark.parametrize('mutate, message', [
    (lambda pin: render(pin, image=REGISTRY + '/eoan/farmer-registry/dashboard-api:main-' + MAIN[:12]), 'not the pinned'),
    (lambda pin: render(pin, auth={'AUTH_ENABLED': 'false', 'AUTH_ISSUER': 'x', 'AUTH_IAM_URL': 'y',
                                   'AUTH_AUDIENCE': prod.COMPONENT, 'AUTH_ROLE': 'charts:read'}), 'prod trust'),
    (lambda pin: render(pin, auth={'AUTH_ENABLED': 'true'}), 'auth settings'),
    (lambda pin: render(pin, auth={'AUTH_ENABLED': 'true', 'AUTH_ISSUER': 'https://keycloak.qa.oanstaging.com/realms/staff',
                                   'AUTH_IAM_URL': 'https://staff-iam-oan.ati.gov.et', 'AUTH_AUDIENCE': prod.COMPONENT,
                                   'AUTH_ROLE': 'charts:read'}), 'prod trust'),
    (lambda pin: render(pin, extra=[{'kind': 'VirtualService', 'metadata': {'name': prod.DEPLOYMENT}}]), 'routed'),
    (lambda pin: yaml.safe_dump({'kind': 'Service', 'metadata': {'name': 'x'}}), 'Expected one Deployment'),
])
def test_render_mismatches_stop(mutate, message):
    pin = enabled()
    with pytest.raises(prod.PinError, match=message):
        prod.check_render(pin, mutate(pin))


def test_duplicate_auth_settings_stop():
    pin = enabled()
    documents = list(yaml.safe_load_all(render(pin)))
    documents[0]['spec']['template']['spec']['containers'][0]['env'].append({'name': 'AUTH_ENABLED', 'value': 'false'})
    with pytest.raises(prod.PinError, match='twice'):
        prod.check_render(pin, yaml.safe_dump_all(documents))


def test_live_pods_on_the_pinned_digest_pass():
    pin = enabled()
    assert 'ready pod' in prod.check_live(pin, *live(pin))


def test_live_mismatches_stop():
    pin = enabled()
    with pytest.raises(prod.PinError, match='no Deployment'):
        prod.check_live(pin, None, {'items': []})
    with pytest.raises(prod.PinError, match='not the pinned digest'):
        prod.check_live(pin, *live(pin, image_id='docker-pullable://x@sha256:' + 'c' * 64))
    with pytest.raises(prod.PinError, match='not the pinned digest'):
        prod.check_live(pin, *live(pin, ready=False))
    deployment, pods = live(pin)
    deployment['status']['readyReplicas'] = 1
    with pytest.raises(prod.PinError, match='Rollout incomplete'):
        prod.check_live(pin, deployment, pods)
    deployment, pods = live(pin)
    deployment = copy.deepcopy(deployment)
    deployment['spec']['template']['spec']['containers'][0]['image'] = 'other@' + DIGEST
    with pytest.raises(prod.PinError, match='Deployment image'):
        prod.check_live(pin, deployment, pods)


def test_terminating_pods_are_ignored():
    pin = enabled()
    deployment, pods = live(pin, replicas=1)
    old = copy.deepcopy(pods['items'][0])
    old['metadata']['deletionTimestamp'] = '2026-12-15T00:00:00Z'
    old['status']['containerStatuses'][0]['imageID'] = 'x@sha256:' + 'd' * 64
    pods['items'].append(old)
    assert prod.check_live(pin, deployment, pods)


def test_prod_deploy_applies_the_layer_last_and_verifies_render_and_pods():
    script = (ROOT / 'ci/deploy/deploy-prod.sh').read_text(encoding='utf-8')
    assert script.index('farmer-identity') < script.index('dashboard_api_prod.py values') < script.index('== hosts')
    assert script.index('check-render') < script.index('DRY_RUN:-0')
    assert script.index('--atomic --wait') < script.rindex('bash ci/dashboard/verify-prod.sh')
    check = (ROOT / 'ci/validation/check_prod_pin.sh').read_text(encoding='utf-8')
    assert 'dashboard_api_prod.py values' in check and 'check-render' in check


def test_promotion_is_an_operator_action_on_staging_only():
    operator = (ROOT / 'ci/pipelines/operator.groovy').read_text(encoding='utf-8')
    assert "'deploy-with-services', 'dashboard-api-promote-main'" in operator
    assert "== 'dashboard-api-promote-main' ? 'dashboard-api-promote' :" in operator
    pipeline = (ROOT / 'ci/pipelines/dashboard-api-promote.groovy').read_text(encoding='utf-8')
    assert 'staging-farmer-kubeconfig' in pipeline and 'prod-farmer-kubeconfig' not in pipeline
    promote = (ROOT / 'ci/dashboard/promote-api-main.sh').read_text(encoding='utf-8')
    assert not re.search(r'docker (buildx )?build ', promote) and "validate_cluster('staging'" in promote
