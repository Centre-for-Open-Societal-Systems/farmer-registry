"""The prod dashboard UI pin: promoted from oan_farmerregistry_dashboard main by digest, its own release on ATI."""
import copy
import datetime
import re
from pathlib import Path
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ci/deploy'))
import dashboard_api_prod as api  # noqa: E402
import dashboard_ui_prod as ui  # noqa: E402

REGISTRY = '379220350808.dkr.ecr.ap-south-1.amazonaws.com'
DIGEST = 'sha256:' + 'b' * 64
MAIN = '4' * 40
TREE = '5' * 40
BUILT = '6' * 40
UAT = REGISTRY + '/oan/farmer-registry/dashboard-ui@' + DIGEST
NOW = datetime.datetime(2026, 12, 15, tzinfo=datetime.timezone.utc)


def enabled():
    return ui.write_pin(REGISTRY, DIGEST, MAIN, TREE, BUILT, UAT, now=NOW)


def api_enabled():
    return api.write_pin(REGISTRY, 'sha256:' + 'a' * 64, '1' * 40, '2' * 40, '3' * 40,
                         REGISTRY + '/eoan/farmer-registry/dashboard-api@sha256:' + 'a' * 64, now=NOW)


def container(pin, image=None, env=None):
    return {'name': 'dashboard', 'image': image or ui.image_ref(pin), 'env': [
        {'name': k, 'value': v} for k, v in (env or {
            'PUBLIC_URL': 'https://farmer-registry-dashboard-oan.ati.gov.et',
            'IAM_URL': 'https://staff-iam-oan.ati.gov.et',
            'COOKIE_DOMAIN': '.ati.gov.et',
            'AUTH_ENABLED': 'true',
            'DASHBOARD_API_AUTH': 'client-credentials',
            'DASHBOARD_API_URL': 'http://farmer-registry-dashboard-api',
        }).items()]}


def render(pin, image=None, env=None, grant='', gateway='istio-system/oan',
           host='farmer-registry-dashboard-oan.ati.gov.et', extra=()):
    job = lambda name, c: {'kind': 'Job', 'metadata': {'name': name}, 'spec': {'template': {'spec': {'containers': [c]}}}}
    setup = container(pin)
    setup['name'] = 'setup'
    setup['env'] = [{'name': 'GRANT_USERS', 'value': grant}]
    documents = [
        {'kind': 'Deployment', 'metadata': {'name': ui.RELEASE},
         'spec': {'template': {'spec': {'containers': [container(pin, image, env)]}}}},
        {'kind': 'Service', 'metadata': {'name': ui.RELEASE}, 'spec': {'type': 'ClusterIP'}},
        job(ui.RELEASE + '-iam-setup', setup),
        job(ui.RELEASE + '-chart-smoke', dict(container(pin), name='verify-charts')),
        {'kind': 'VirtualService', 'metadata': {'name': ui.RELEASE + '-public'},
         'spec': {'hosts': [host], 'gateways': [gateway]}},
        *extra,
    ]
    return yaml.safe_dump_all(documents)


def live(pin, replicas=1, image_id=None, ready=True):
    deployment = {'spec': {'replicas': replicas, 'template': {'spec': {'containers': [
        {'name': 'dashboard', 'image': ui.image_ref(pin)}]}}},
        'status': {'updatedReplicas': replicas, 'readyReplicas': replicas}}
    pods = {'items': [{'metadata': {}, 'status': {'containerStatuses': [
        {'name': 'dashboard', 'ready': ready,
         'imageID': image_id or 'docker-pullable://' + pin['image']['repository'] + '@' + pin['image']['digest']}]}}
        for _ in range(replicas)]}
    return deployment, pods


def test_the_committed_pin_is_valid_disabled_and_pins_the_staging_chart():
    pin = ui.load()
    assert pin['sourceBranch'] == 'main' and pin['sourceRepository'] == ui.SOURCE
    assert pin['enabled'] is False
    assert pin['chart']['name'] == 'farmer-registry-dashboard' and pin['chart']['version'] == '0.1.2'
    ui.require_api(pin, api.load())


def test_written_pin_is_main_tagged_keeps_the_uat_digest_and_the_chart():
    pin = enabled()
    assert pin['image'] == {'repository': REGISTRY + '/eoan/farmer-registry/dashboard-ui',
                            'tag': 'main-444444444444', 'digest': DIGEST}
    assert pin['promotedFrom'] == {'environment': 'staging', 'image': UAT, 'observedAt': '2026-12-15T00:00:00Z'}
    assert pin['chart'] == ui.load()['chart']
    assert ui.image_ref(pin) == REGISTRY + '/eoan/farmer-registry/dashboard-ui:main-444444444444@' + DIGEST
    assert ui.values(pin) == {'image': {'repository': REGISTRY + '/eoan/farmer-registry/dashboard-ui',
                                        'tag': 'main-444444444444@' + DIGEST}}


@pytest.mark.parametrize('change', [
    lambda p: p.update(sourceBranch='staging'),
    lambda p: p.update(sourceRepository='https://github.com/x/fork.git'),
    lambda p: p['chart'].update(sha256='0' * 63),
    lambda p: p['chart'].update(version='0.1.3'),
    lambda p: p['chart'].update(url=p['chart']['url'].replace('59f9fd3136f1964732f7c35a2c74144ae41c9532', 'main')),
    lambda p: p.update(enabled='yes'),
    lambda p: p['image'].update(tag='latest'),
    lambda p: p['image'].update(repository=REGISTRY + '/oan/farmer-registry/dashboard-ui'),
    lambda p: p['image'].update(digest='sha256:short'),
    lambda p: p['promotedFrom'].update(image=REGISTRY + '/oan/farmer-registry/dashboard-ui@sha256:' + 'c' * 64),
    lambda p: p['promotedFrom'].update(environment='develop'),
    lambda p: p.update(builtFrom='abc'),
])
def test_pin_fields_are_strict(change):
    pin = copy.deepcopy(enabled())
    change(pin)
    with pytest.raises(ui.PinError):
        ui.validate(pin)


def test_disabled_pin_carries_nothing_and_deploys_nothing():
    pin = copy.deepcopy(ui.load())
    pin['image'] = enabled()['image']
    with pytest.raises(ui.PinError, match='disabled pin'):
        ui.validate(pin)
    with pytest.raises(ui.PinError, match='nothing to deploy'):
        ui.values(ui.load())
    assert 'left as it is' in ui.check_live(ui.load(), None, {'items': []})


def test_the_ui_needs_the_dashboard_api_on_prod():
    with pytest.raises(ui.PinError, match='dashboard API'):
        ui.require_api(enabled(), api.load())
    ui.require_api(enabled(), api_enabled())


def test_render_with_the_pinned_image_and_prod_settings_passes():
    pin = enabled()
    assert 'farmer-registry-dashboard-oan.ati.gov.et' in ui.check_render(pin, render(pin))


@pytest.mark.parametrize('kwargs, message', [
    ({'image': REGISTRY + '/oan/farmer-registry/dashboard-ui:8aa8dd8ab773@' + DIGEST}, 'not the pinned'),
    ({'env': {'PUBLIC_URL': 'https://farmer-registry-dashboard.qa.oanstaging.com'}}, 'PUBLIC_URL'),
    ({'grant': 'admin'}, 'grants'),
    ({'gateway': 'farmer-registry-dashboard-public'}, 'VirtualService'),
    ({'host': 'farmer-registry-dashboard.ati.gov.et'}, 'VirtualService'),
    ({'extra': [{'kind': 'CronJob', 'metadata': {'name': 'ecr'}, 'spec': {}}]}, 'Gateway or ECR'),
])
def test_render_mismatches_stop(kwargs, message):
    pin = enabled()
    with pytest.raises(ui.PinError, match=message):
        ui.check_render(pin, render(pin, **kwargs))


def test_a_hook_on_another_image_stops():
    pin = enabled()
    documents = list(yaml.safe_load_all(render(pin)))
    documents[3]['spec']['template']['spec']['containers'][0]['image'] = 'node:24'
    with pytest.raises(ui.PinError, match='chart-smoke'):
        ui.check_render(pin, yaml.safe_dump_all(documents))


def test_live_pods_on_the_pinned_digest_pass_and_others_stop():
    pin = enabled()
    assert 'ready pod' in ui.check_live(pin, *live(pin))
    with pytest.raises(ui.PinError, match='not the pinned digest'):
        ui.check_live(pin, *live(pin, image_id='docker-pullable://x@sha256:' + 'c' * 64))
    with pytest.raises(ui.PinError, match='not the pinned digest'):
        ui.check_live(pin, *live(pin, ready=False))
    with pytest.raises(ui.PinError, match='no Deployment'):
        ui.check_live(pin, None, {'items': []})
    deployment, pods = live(pin)
    deployment['status']['readyReplicas'] = 0
    with pytest.raises(ui.PinError, match='Rollout incomplete'):
        ui.check_live(pin, deployment, pods)


def test_prod_values_are_ati_and_grant_no_one():
    values = yaml.safe_load((ROOT / 'helm/environments/prod/farmer-dashboard.yaml').read_text(encoding='utf-8'))
    assert ui.HOST.fullmatch(values['host'])
    assert values['iam'] == {'url': 'https://staff-iam-oan.ati.gov.et', 'cookieDomain': '.ati.gov.et'}
    assert values['iamSetup']['grantUsers'] == []
    assert values['ecrPullSecret'] == {'enabled': False} and values['imagePullSecrets'] == [{'name': 'ecr-creds'}]
    assert values['ingress']['public']['existingGateway'] == ui.GATEWAY
    assert 'image' not in values   # only the pin sets the image
    assert not re.search(r'oanstaging|development', yaml.safe_dump(values))


def test_prod_deploy_delivers_the_ui_after_the_registry_and_only_through_the_gate():
    script = (ROOT / 'ci/deploy/deploy-prod.sh').read_text(encoding='utf-8')
    assert script.index('dashboard_ui_prod.py check') < script.index('helm upgrade "$HELM_RELEASE"')
    assert script.index('DRY_RUN=1 bash ci/deploy/deploy-prod-dashboard-ui.sh') < script.index('exit 0')
    assert script.rindex('bash ci/dashboard/verify-prod.sh') < script.rindex('bash ci/deploy/deploy-prod-dashboard-ui.sh')
    deploy = (ROOT / 'ci/deploy/deploy-prod-dashboard-ui.sh').read_text(encoding='utf-8')
    order = ['python3 ci/deploy/dashboard_ui_prod.py enabled', 'validate_cluster(',
             'sh "$work/install/hosts-check.sh"', 'python3 ci/deploy/dashboard_ui_prod.py check-render',
             'if [ "${DRY_RUN:-0}" = 1 ]', '--reset-values --atomic --wait', 'bash ci/dashboard/verify-prod-ui.sh']
    assert [deploy.index(step) for step in order] == sorted(deploy.index(step) for step in order)
    check = (ROOT / 'ci/validation/check_prod_pin.sh').read_text(encoding='utf-8')
    assert 'dashboard_ui_prod.py check-render' in check


def test_promotion_is_an_operator_action_on_staging_only_and_never_builds():
    operator = (ROOT / 'ci/pipelines/operator.groovy').read_text(encoding='utf-8')
    assert "'dashboard-api-promote-main', 'dashboard-ui-promote-main']" in operator
    assert "'dashboard-ui-promote' : environment" in operator
    pipeline = (ROOT / 'ci/pipelines/dashboard-ui-promote.groovy').read_text(encoding='utf-8')
    assert 'staging-farmer-kubeconfig' in pipeline and 'prod-farmer-kubeconfig' not in pipeline
    assert 'promote-ui-main.sh' in pipeline and 'promotion/dashboard-ui-prod.json' in pipeline
    promote = (ROOT / 'ci/dashboard/promote-ui-main.sh').read_text(encoding='utf-8')
    assert not re.search(r'docker (buildx )?build ', promote) and "validate_cluster('staging'" in promote
    assert 'oan_farmerregistry_dashboard.git' in promote and 'path=eoan/farmer-registry/dashboard-ui' in promote
    assert 'dashboard-api' not in promote
