"""Fail-closed package and image gates for the pinned OAN chart."""
import copy
import hashlib
import io
import os
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'ci/deploy'))
import oan_chart
import oan_compat
import deployment


def test_rendered_partner_and_worker_have_awe_configuration():
    chart = Path(__file__).resolve().parents[2] / 'helm/openg2p-farmer-registry'
    dependencies = chart / 'charts'
    if not (dependencies / 'openg2p-registry-1.3.2.tgz').exists() and not (dependencies / 'openg2p-registry').is_dir():
        if os.environ.get('OAN_REQUIRE_CHART_DEPENDENCY') == '1':
            pytest.fail('the chart job must build the platform chart dependency before this contract test')
        pytest.skip('the platform chart dependency is not built; the chart job runs this test after helm dependency build')
    rendered = subprocess.run(
        ['helm', 'template', 'farmer-registry', str(chart), '--namespace', 'agri-farmer',
         '--set', 'global.baseDomain=example.org'],
        check=True, capture_output=True, text=True,
    ).stdout
    workloads = {doc['metadata']['name']: doc for doc in yaml.safe_load_all(rendered)
                 if isinstance(doc, dict) and doc.get('kind') == 'Deployment'}
    required = {
        'farmer-registry-partner-api': {
            'REGISTRY_PARTNER_API_AWE_ENABLED', 'REGISTRY_PARTNER_API_AWE_BASE_URL',
            'REGISTRY_PARTNER_API_AWE_DEFAULT_CALLBACK_URL', 'REGISTRY_PARTNER_API_AWE_CALLBACK_SECRET_ID',
            'REGISTRY_PARTNER_API_AWE_HTTP_TIMEOUT_SECONDS', 'REGISTRY_PARTNER_API_VALIDATE_ATTRIBUTE_VALUES',
            'REGISTRY_PARTNER_API_MASTER_DATA_CLIENT_ID', 'REGISTRY_PARTNER_API_MASTER_DATA_TOKEN_URL',
            'REGISTRY_PARTNER_API_MASTER_DATA_CLIENT_SECRET',
        },
        'farmer-registry-celery-worker': {
            'REGISTRY_CELERY_WORKERS_AWE_ENABLED', 'REGISTRY_CELERY_WORKERS_AWE_BASE_URL',
            'REGISTRY_CELERY_WORKERS_AWE_DEFAULT_CALLBACK_URL', 'REGISTRY_CELERY_WORKERS_AWE_CALLBACK_SECRET_ID',
            'REGISTRY_CELERY_WORKERS_AWE_HTTP_TIMEOUT_SECONDS',
            'REGISTRY_CELERY_WORKERS_AWE_CLIENT_ID', 'REGISTRY_CELERY_WORKERS_AWE_TOKEN_URL',
            'REGISTRY_CELERY_WORKERS_AWE_TOKEN_ISSUER_BASE_URL',
            'REGISTRY_CELERY_WORKERS_AWE_CLIENT_SECRET', 'REGISTRY_CELERY_WORKERS_VALIDATE_ATTRIBUTE_VALUES',
        },
    }
    for name, expected in required.items():
        env = workloads[name]['spec']['template']['spec']['containers'][0]['env']
        assert expected <= {entry['name'] for entry in env}
        if name.endswith('celery-worker'):
            secret_name = 'REGISTRY_CELERY_WORKERS_AWE_CLIENT_SECRET'
        else:
            secret_name = 'REGISTRY_PARTNER_API_MASTER_DATA_CLIENT_SECRET'
        secret = next(entry for entry in env if entry['name'] == secret_name)
        assert secret['valueFrom']['secretKeyRef'] == {
            'name': 'farmer-registry-staff-portal', 'key': 'client_secret'}
    partner_env = {entry['name']: entry for entry in workloads['farmer-registry-partner-api']
                   ['spec']['template']['spec']['containers'][0]['env']}
    assert partner_env['REGISTRY_PARTNER_API_MASTER_DATA_CLIENT_ID']['value'] == 'farmer-registry-staff-portal'
    assert partner_env['REGISTRY_PARTNER_API_MASTER_DATA_TOKEN_URL']['value'] == (
        'https://keycloak.example.org/realms/staff/protocol/openid-connect/token')
    assert not any(name.startswith('REGISTRY_PARTNER_API_AWE_') and name.rsplit('_', 1)[-1] in {
        'CLIENT_ID', 'CLIENT_SECRET', 'TOKEN_URL', 'TOKEN_ISSUER_BASE_URL'} for name in partner_env)


def test_default_base_domain_is_fully_evaluated():
    chart = Path(__file__).resolve().parents[2] / 'helm/openg2p-farmer-registry'
    if not (chart / 'charts/openg2p-registry-1.3.2.tgz').exists() and not (chart / 'charts/openg2p-registry').is_dir():
        if os.environ.get('OAN_REQUIRE_CHART_DEPENDENCY') == '1':
            pytest.fail('the chart job must build the platform chart dependency before this contract test')
        pytest.skip('the platform chart dependency is not built; the chart job runs this test after helm dependency build')
    rendered = subprocess.run(
        ['helm', 'template', 'farmer-registry', str(chart), '--namespace', 'agri-farmer'],
        check=True, capture_output=True, text=True,
    ).stdout
    assert '{{' not in rendered
    assert 'keycloak.agri-farmer.openg2p.org' in rendered
    assert 'staff-farmer.agri-farmer.openg2p.org' in rendered


def archive(path, version=None, annotations=None):
    pin = oan_chart.profile()
    archive_platform = pin.get('archivePlatformVersion') or pin['platformVersion']
    version = version or archive_platform
    chart = {'name': pin['name'], 'version': pin['version'], 'appVersion': archive_platform,
             'dependencies': [{'alias': 'registry', 'name': 'openg2p-registry',
                               'version': archive_platform, 'repository': 'https://openg2p.github.io/openg2p-helm'}]}
    if annotations is not None:
        chart['annotations'] = annotations
    with tarfile.open(path, 'w:gz') as target:
        for name, value in [('Chart.yaml', chart), ('charts/openg2p-registry/Chart.yaml',
                             {'name': 'openg2p-registry', 'version': version})]:
            data = yaml.safe_dump(value).encode()
            entry = tarfile.TarInfo(pin['name'] + '/' + name)
            entry.size = len(data)
            target.addfile(entry, io.BytesIO(data))
    return {**pin, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def test_archive_missing_corrupt_checksum_and_incompatible_child(tmp_path, monkeypatch):
    path = tmp_path / 'package.tgz'
    with pytest.raises(OSError):
        oan_chart.verify(path)
    pin = archive(path)
    monkeypatch.setattr(oan_chart, 'profile', lambda: pin)
    assert oan_chart.verify(path) == pin
    path.write_bytes(path.read_bytes() + b'changed')
    with pytest.raises(ValueError, match='checksum'):
        oan_chart.verify(path)
    pin = archive(path, 'wrong')
    with pytest.raises(ValueError, match='dependency'):
        oan_chart.verify(path)


def test_archive_must_record_the_source_the_pin_names(tmp_path, monkeypatch):
    path = tmp_path / 'package.tgz'
    source = {'oan.org/source-commit': 'a' * 40, 'oan.org/promoted-from': '1.0.2-develop.52'}
    built = archive(path, annotations=source)
    pin = {**built, 'sourceCommit': 'a' * 40, 'promotedFrom': '1.0.2-develop.52'}
    monkeypatch.setattr(oan_chart, 'profile', lambda: pin)
    assert oan_chart.verify(path) == pin
    # A pin without the fields (dev builds) does not need the annotations.
    assert oan_chart.verify(path, built) == built
    for field, wrong in (('sourceCommit', 'b' * 40), ('promotedFrom', '1.0.2-develop.41')):
        with pytest.raises(ValueError, match='does not match the pin'):
            oan_chart.verify(path, {**pin, field: wrong})
    bare = archive(path)
    with pytest.raises(ValueError, match='source-commit'):
        oan_chart.verify(path, {**bare, 'sourceCommit': 'a' * 40})


def workload():
    return {'kind': 'Deployment', 'metadata': {'name': 'farmer-registry-staff-portal-api',
            'labels': {'helm.sh/chart': 'old'}}, 'spec': {'template': {'spec': {
            'containers': [{'name': 'api', 'image': 'example/api:installed', 'env': [{'name': 'A', 'value': '1'}]}],
            'initContainers': [{'name': 'init', 'image': 'example/init:installed', 'env': [
                {'name': 'PASSWORD', 'valueFrom': {'secretKeyRef': {'name': 'installed', 'key': 'password'}}}]}]}}}}


def test_dev_digest_set_pins_both_celery_seed_and_sanity():
    ecr = '123456789012.dkr.ecr.ap-south-1.amazonaws.com'
    tag = 'a' * 12
    images = {component: {'tag': tag, 'digest': 'sha256:' + 'b' * 64} for _, _, component in deployment.COMPONENTS.values()}
    values = {'global': {'registryHostname': 'farmer-registry.development.oanstaging.com'}}
    result = deployment.prepare(values, [workload()], ecr, tag, images=images)
    for component in deployment.COMPONENTS:
        assert result['registry'][component]['image']['tag'] == tag + '@sha256:' + 'b' * 64
        assert result['registry'][component]['image']['digest'] == ''
    assert result['analytics']['image']['tag'] == tag + '@sha256:' + 'b' * 64


def test_normal_guard_checks_init_environment_and_new_pvc():
    before = workload()
    after = copy.deepcopy(before)
    deployment.pod(after)['initContainers'][0]['env'][0]['valueFrom']['secretKeyRef']['name'] = 'changed'
    with pytest.raises(ValueError, match='environment/Secret'):
        deployment.validate([before], [after], '123456789012.dkr.ecr.ap-south-1.amazonaws.com', 'a' * 12)


def test_pin_is_the_deployed_dev_chart_without_promotion_flags():
    pin = oan_chart.profile()
    assert (pin['environment'], pin['namespace'], pin['release']) == ('dev', 'farmer', 'farmer-registry')
    # The version moves with reviewed pin pull requests (ci/deploy/bump_pin.py); the platform only with the images.
    assert re.fullmatch(r'1\.0\.0-dev\.\d+', pin['version'])
    assert pin['platformVersion'] == '1.3.2'
    assert pin['archivePlatformVersion'] == '1.2.2-rc.625'
    assert 'promotionReady' not in pin and 'freshDatabaseEpoch' not in pin


def test_deployment_requires_the_dev_pin_for_dev(monkeypatch):
    original = oan_chart.profile('dev')
    with pytest.raises(ValueError, match='archive still packages platform 1.2.2-rc.625'):
        oan_chart.require_deployable('dev')
    monkeypatch.setattr(oan_chart, 'profile', lambda environment=None: {**original, 'archivePlatformVersion': None})
    oan_chart.require_deployable('dev')
    monkeypatch.setattr(oan_chart, 'profile', lambda environment=None: {**original, 'environment': 'staging'})
    with pytest.raises(ValueError, match='Deployment blocked'):
        oan_chart.require_deployable('dev')


def test_new_dev_values_pin_applies_to_built_charts(tmp_path, monkeypatch):
    pinned = oan_chart.values_url("dev")
    built_pin = tmp_path / "pin.json"
    built_pin.write_text('{"version": "1.0.5-develop.1"}', encoding="utf-8")
    monkeypatch.setenv("OAN_BUILT_CHART_PIN", str(built_pin))
    assert oan_chart.profile("dev")["version"] == "1.0.5-develop.1"
    assert oan_chart.values_url("dev") == pinned
    assert pinned[0].endswith("/environments/dev/values/farmer.yaml")


def test_staging_pin_is_the_dev_chart_made_for_staging():
    dev, staging = oan_chart.profile('dev'), oan_chart.profile('staging')
    assert (staging['environment'], staging['namespace'], staging['release']) == ('staging', 'farmer', 'farmer-registry')
    # Staging is pinned to oan-helm d7588ad (chart dev.20) and moves only by a reviewed change; dev follows
    # oan-helm main through pin pull requests. Same chart name; dev may run a newer reviewed platform first.
    assert staging['name'] == dev['name']
    assert {staging['platformVersion'], dev['platformVersion']} <= oan_compat.REVIEWED_PLATFORMS
    assert (staging['version'], staging['platformVersion']) == ('1.0.0-dev.20', '1.2.2-rc.614')
    assert staging['repository'].split('/')[-3] == staging['values']['commit']


def test_staging_is_accepted_and_every_other_environment_rejected():
    with pytest.raises(ValueError, match='archive still packages platform 1.2.2-rc.625'):
        oan_chart.require_deployable('dev')
    oan_chart.require_deployable('staging')
    oan_chart.require_deployable('prod')
    for other in ('staging-legacy', 'production', '', 'Staging', 'Prod'):
        with pytest.raises(ValueError, match='Deployment blocked'):
            oan_chart.require_deployable(other)
    with pytest.raises(ValueError):
        oan_chart.profile('production')


def test_pin_environment_must_equal_the_requested_one(monkeypatch):
    original = oan_chart.profile('staging')
    monkeypatch.setattr(oan_chart, 'profile', lambda environment=None: {**original, 'environment': 'dev'})
    with pytest.raises(ValueError, match='Deployment blocked'):
        oan_chart.require_deployable('staging')


def test_profile_follows_the_delivery_environment_variable(monkeypatch):
    monkeypatch.setenv('DELIVERY_ENVIRONMENT', 'staging')
    assert oan_chart.profile()['environment'] == 'staging'
    monkeypatch.delenv('DELIVERY_ENVIRONMENT')
    assert oan_chart.profile()['environment'] == 'dev'


def test_staging_values_are_pinned_by_commit_and_checksum(monkeypatch):
    url, digest = oan_chart.values_url('staging')
    assert url.endswith('/' + oan_chart.profile('staging')['values']['commit'] + '/environments/staging/values/farmer.yaml')
    assert len(digest) == 64
    unpinned = {**oan_chart.profile('staging'), 'values': {'path': 'environments/staging/values/farmer.yaml', 'commit': '', 'sha256': ''}}
    monkeypatch.setattr(oan_chart, 'profile', lambda environment=None: unpinned)
    with pytest.raises(ValueError, match='not pinned'):
        oan_chart.values_url('staging')
    pinned = {**unpinned, 'values': {
        'path': 'environments/staging/values/farmer.yaml', 'commit': 'a' * 40, 'sha256': 'b' * 64}}
    monkeypatch.setattr(oan_chart, 'profile', lambda environment=None: pinned)
    url, digest = oan_chart.values_url('staging')
    assert url == 'https://raw.githubusercontent.com/Centre-for-Open-Societal-Systems/oan-helm/' + 'a' * 40 + '/environments/staging/values/farmer.yaml'
    assert digest == 'b' * 64
    pinned['values']['path'] = '../../etc/passwd'
    with pytest.raises(ValueError, match='not pinned'):
        oan_chart.values_url('staging')



def test_prod_pin_is_a_published_chart_from_the_channel_its_version_names():
    prod = oan_chart.profile('prod')
    assert (prod['environment'], prod['namespace'], prod['release']) == ('prod', 'farmer', 'farmer-registry')
    assert prod['name'] == oan_chart.profile('dev')['name']
    assert prod['platformVersion'] in oan_compat.REVIEWED_PLATFORMS
    # The channel folder follows the version: N.N.N-develop.N from develop/, -staging.N or -rc.N from staging/,
    # N.N.N from release/. The archive is read at a fixed oan-helm commit.
    commit, channel = prod['repository'].rstrip('/').split('/')[-3], prod['repository'].rstrip('/').split('/')[-1]
    assert re.fullmatch(r'[0-9a-f]{40}', commit)
    expected = ('develop' if '-develop.' in prod['version'] else
                'staging' if re.search(r'-(staging|rc)\.', prod['version']) else 'release')
    assert channel == expected
    assert re.fullmatch(r'[0-9a-f]{64}', prod['sha256'])


def test_prod_runs_only_a_chart_staging_promoted_and_tested():
    # Prod deploys the images staging (UAT) already ran: a staging rc or a release, never a develop build, and the
    # pin names the farmer-registry commit and the develop build the rc was promoted from (checked by verify()).
    prod = oan_chart.profile('prod')
    assert '-develop.' not in prod['version'] and not prod['repository'].rstrip('/').endswith('/develop'), (
        'prod must not pin a develop build; pin the staging rc that promoted it')
    assert re.fullmatch(r'\d+\.\d+\.\d+(-(staging|rc)\.\d+)?', prod['version'])
    assert re.fullmatch(r'[0-9a-f]{40}', prod.get('sourceCommit', '')), 'prod pin must name its source commit'
    if '-' in prod['version']:
        assert re.fullmatch(r'\d+\.\d+\.\d+-develop\.\d+', prod.get('promotedFrom', '')), (
            'a staging rc pin must name the develop build it was promoted from')


def test_prod_values_files_are_the_ati_overlay_in_helm_order(monkeypatch):
    files = oan_chart.values_files('prod')
    commit = oan_chart.profile('prod')['values']['commit']
    base = 'https://raw.githubusercontent.com/Centre-for-Open-Societal-Systems/oan-helm/' + commit + '/'
    assert [url for url, _ in files] == [base + 'environments/ati/values/domain.yaml',
                                         base + 'environments/ati/values/hosts/farmer.yaml',
                                         base + 'environments/ati/values/farmer.yaml']
    assert all(re.fullmatch(r'[0-9a-f]{64}', digest) for _, digest in files)
    original = oan_chart.profile('prod')
    for values in ({'commit': '', 'files': original['values']['files']}, {'commit': 'a' * 40, 'files': []},
                   {'commit': 'a' * 40, 'files': [{'path': '../../etc/passwd', 'sha256': 'b' * 64}]},
                   {'commit': 'a' * 40, 'files': [{'path': 'environments/ati/values/farmer.yaml', 'sha256': ''}]}):
        monkeypatch.setattr(oan_chart, 'profile', lambda environment=None, values=values: {**original, 'values': values})
        with pytest.raises(ValueError, match='not pinned'):
            oan_chart.values_files('prod')


def test_values_files_command_prints_one_url_and_checksum_per_line():
    import subprocess
    script = Path(oan_chart.__file__)
    out = subprocess.run([sys.executable, str(script), 'values-files', 'prod'], capture_output=True, text=True, check=True)
    assert [line.split() for line in out.stdout.splitlines()] == [[url, digest] for url, digest in oan_chart.values_files('prod')]

def _running(tmp_path, version, chart='openg2p-farmer-registry'):
    path = tmp_path / 'running-chart.json'
    path.write_text('' if version is None else
                    '{"name": "farmer-registry", "chart": "%s", "version": "%s", "appVersion": "1.2.2-rc.625"}'
                    % (chart, version), encoding='utf-8')
    return path


def test_semver_orders_rc_after_dev_and_numbers_numerically():
    order = ['1.0.0-dev.2', '1.0.0-dev.20', '1.0.0-rc.9', '1.0.0-rc.882', '1.0.0', '1.0.1-dev.1']
    assert sorted(order, key=oan_chart._semver) == order
    with pytest.raises(ValueError):
        oan_chart._semver('latest')


def test_operator_path_never_installs_a_chart_older_than_staging_runs(tmp_path):
    pin = oan_chart.profile('staging')
    # Staging runs a promoted rc newer than the pin: the operator action stops and says why.
    with pytest.raises(ValueError, match='would downgrade') as blocked:
        oan_chart.require_current('staging', _running(tmp_path, '1.0.0-rc.99999'))
    assert pin['version'] in str(blocked.value) and '1.0.0-rc.99999' in str(blocked.value)
    # The release runs the pinned chart, or there is no release yet (first install): allowed.
    assert 'not older' in oan_chart.require_current('staging', _running(tmp_path, pin['version']))
    assert 'no staging release' in oan_chart.require_current('staging', _running(tmp_path, None))
    with pytest.raises(ValueError, match='runs chart'):
        oan_chart.require_current('staging', _running(tmp_path, pin['version'], chart='other-chart'))


def test_operator_scripts_check_the_running_chart_before_installing():
    root = Path(__file__).resolve().parents[2]
    for script in ('ci/deploy/deploy-rc.sh', 'ci/deploy/fresh-install-staging.sh'):
        text = (root / script).read_text(encoding='utf-8')
        check = text.index('guard require-current staging')
        assert text.index('helm get metadata "$HELM_RELEASE"') < check
        assert check < text.index('guard verify "$CHART"')
        # A metadata read that fails for any reason other than a missing release stops the run.
        assert "grep -q 'not found'" in text


def built_prod_pin(tmp_path, monkeypatch, version='1.0.15-main.3', environment='prod'):
    built = {'name': 'openg2p-farmer-registry', 'version': version, 'sha256': 'a' * 64,
             'platformVersion': oan_chart.profile('prod')['platformVersion'], 'environment': environment,
             'namespace': 'farmer', 'release': 'farmer-registry'}
    path = tmp_path / 'pin.json'
    path.write_text(json.dumps(built))
    monkeypatch.setenv('OAN_BUILT_CHART_PIN', str(path))
    return built


def test_prod_uses_the_built_pin_with_the_committed_ati_values(tmp_path, monkeypatch):
    built_prod_pin(tmp_path, monkeypatch)
    prod = oan_chart.profile('prod')
    assert prod['version'] == '1.0.15-main.3'
    assert prod['values'] == oan_chart.profile('prod', use_built=False)['values']
    assert oan_chart.values_files('prod')                     # the ATI files still come from the reviewed pin


def test_a_built_dev_pin_is_never_used_for_prod(tmp_path, monkeypatch):
    built_prod_pin(tmp_path, monkeypatch, environment='dev')
    with pytest.raises(ValueError, match='not for prod'):
        oan_chart.profile('prod')


def test_a_main_build_of_the_release_prod_already_runs_is_refused(tmp_path, monkeypatch):
    # main sorts before staging at the same release, so 1.0.13-main.1 is older than 1.0.13-staging.31.
    built_prod_pin(tmp_path, monkeypatch, version='1.0.13-main.1')
    metadata = tmp_path / 'metadata.json'
    metadata.write_text(json.dumps({'chart': 'openg2p-farmer-registry', 'version': '1.0.13-staging.31',
                                    'appVersion': '1.2.2-rc.625'}))
    with pytest.raises(ValueError, match='downgrade'):
        oan_chart.require_current('prod', metadata)
    built_prod_pin(tmp_path, monkeypatch, version='1.0.15-main.1')
    assert 'not older' in oan_chart.require_current('prod', metadata)
