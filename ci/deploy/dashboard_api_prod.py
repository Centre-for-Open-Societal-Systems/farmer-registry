"""The Farmer dashboard API on prod (ATI): one immutable image, promoted from dashboard-api `main`, checked end to end.

The dashboard API is not a release of its own: it is `dashboardApi` of the Farmer chart (release farmer-registry), so
prod receives it only through the gated operator job (ci/pipelines/prod.groovy -> ci/deploy/deploy-prod.sh). The
packaged chart's `dashboardApi.image` is a stale default; prod takes the image from ci/deploy/dashboard-api-prod.json
instead, which ci/dashboard/promote-api-main.sh writes after it has proved three things:

  1. the image is the one UAT (staging) runs, by digest;
  2. its org.opencontainers.image.revision commit has the same git tree as the head of dashboard-api `main`
     (main changes only through a staging -> main merge commit, so the tree, not the commit id, is what UAT tested);
  3. the same digest is in ECR under eoan/farmer-registry/dashboard-api:main-<main commit 12> (an immutable tag,
     copied, never rebuilt).

Commands (all offline except where a file produced by kubectl or helm is passed in):

  python3 ci/deploy/dashboard_api_prod.py check                    # the pin is well formed
  python3 ci/deploy/dashboard_api_prod.py values <out.yaml>        # the prod values layer deploy-prod.sh adds last
  python3 ci/deploy/dashboard_api_prod.py check-render <render>    # helm template / dry-run output matches the pin
  python3 ci/deploy/dashboard_api_prod.py check-live <deploy.json|-> <pods.json>   # what prod runs matches the pin
  python3 ci/deploy/dashboard_api_prod.py write-pin --registry R --digest D --main-commit C --main-tree T \
          --built-from B --uat-image I                             # the pin promote-api-main.sh proposes
"""
import argparse
import datetime
import json
from pathlib import Path
import re
import sys

import yaml

PIN = Path(__file__).with_name('dashboard-api-prod.json')
COMPONENT = 'farmer-registry-dashboard-api'
SOURCE = 'https://github.com/Centre-for-Open-Societal-Systems/farmer-registry-dashboard-api.git'
BRANCH = 'main'
RELEASE = 'farmer-registry'
NAMESPACE = 'farmer'
DEPLOYMENT = RELEASE + '-dashboard-api'
CONTAINER = 'dashboard-api'
IMAGE_PATH = 'eoan/farmer-registry/dashboard-api'

SHA = re.compile(r'[0-9a-f]{40}')
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
REGISTRY = re.compile(r'\d{12}\.dkr\.ecr\.ap-south-1\.amazonaws\.com')
UAT_IMAGE = re.compile(r'\d{12}\.dkr\.ecr\.ap-south-1\.amazonaws\.com/[a-z0-9/-]+@sha256:[0-9a-f]{64}')

# Prod trust, as ATI already configures the Crop and Livestock dashboard APIs (oan-helm environments/ati/values):
# the staff realm of ATI's Keycloak and the staff IAM. The Farmer chart takes them as dashboardApi.env literals, which
# it renders through tpl, so the base domain comes from oan-helm's environments/ati/values/domain.yaml.
AUTH = {
    'AUTH_ENABLED': 'true',
    'AUTH_ISSUER': 'https://keycloak-oan.{{ .Values.global.baseDomain }}/realms/staff',
    'AUTH_IAM_URL': 'https://staff-iam-oan.{{ .Values.global.baseDomain }}',
    'AUTH_AUDIENCE': COMPONENT,
    'AUTH_ROLE': 'charts:read',
}
RENDERED_AUTH = {
    'AUTH_ENABLED': re.compile(r'true'),
    'AUTH_ISSUER': re.compile(r'https://keycloak-oan\.[a-z0-9.-]+/realms/staff'),
    'AUTH_IAM_URL': re.compile(r'https://staff-iam-oan\.[a-z0-9.-]+'),
    'AUTH_AUDIENCE': re.compile(re.escape(COMPONENT)),
    'AUTH_ROLE': re.compile(r'charts:read'),
}


class PinError(ValueError):
    pass


def load(path=PIN):
    return validate(json.loads(Path(path).read_text(encoding='utf-8')))


def validate(pin):
    """The pin must name dashboard-api main and, when enabled, one digest-pinned image whose provenance is recorded."""
    if pin.get('component') != COMPONENT or pin.get('sourceRepository') != SOURCE or pin.get('sourceBranch') != BRANCH:
        raise PinError('The prod dashboard API pin must name %s, branch %s' % (SOURCE, BRANCH))
    if pin.get('enabled') is False:
        extra = {'image', 'sourceCommit', 'sourceTree', 'builtFrom', 'promotedFrom'} & set(pin)
        if extra:
            raise PinError('A disabled pin carries no image or provenance; found %s' % ', '.join(sorted(extra)))
        return pin
    if pin.get('enabled') is not True:
        raise PinError('enabled must be true or false')
    for field in ('sourceCommit', 'sourceTree', 'builtFrom'):
        if not SHA.fullmatch(str(pin.get(field, ''))):
            raise PinError('%s must be a full 40-character commit or tree id' % field)
    image = pin.get('image') or {}
    if set(image) != {'repository', 'tag', 'digest'}:
        raise PinError('image needs exactly repository, tag and digest')
    registry, _, path = str(image['repository']).partition('/')
    if not REGISTRY.fullmatch(registry) or path != IMAGE_PATH:
        raise PinError('image.repository must be <account>.dkr.ecr.ap-south-1.amazonaws.com/' + IMAGE_PATH)
    if image['tag'] != 'main-' + pin['sourceCommit'][:12]:
        raise PinError('image.tag must be main-<first 12 characters of sourceCommit>')
    if not DIGEST.fullmatch(str(image['digest'])):
        raise PinError('image.digest must be sha256:<64 hex>')
    promoted = pin.get('promotedFrom') or {}
    if promoted.get('environment') != 'staging' or not UAT_IMAGE.fullmatch(str(promoted.get('image', ''))):
        raise PinError('promotedFrom must record the staging image, as <repository>@sha256:<digest>')
    if promoted['image'].rpartition('@')[2] != image['digest']:
        raise PinError('The promoted image must have the digest UAT runs: promotion copies, it never rebuilds')
    return pin


def image_ref(pin):
    return '%s@%s' % (pin['image']['repository'], pin['image']['digest'])


def values(pin):
    """The values layer deploy-prod.sh applies after every other prod layer. Disabled: nothing of the API renders."""
    if not pin['enabled']:
        return {'dashboardApi': {'enabled': False}}
    return {'dashboardApi': {
        'enabled': True,
        'image': dict(pin['image']),
        'env': dict(AUTH),
        'virtualService': {'enabled': False},
    }}


def _documents(text):
    return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]


def _named(documents, kind, name):
    return [d for d in documents if d.get('kind') == kind and (d.get('metadata') or {}).get('name') == name]


def check_render(pin, text):
    """The rendered prod release has the pinned image, the prod trust settings and no public route, or no API at all."""
    documents = _documents(text)
    deployments = _named(documents, 'Deployment', DEPLOYMENT)
    if not pin['enabled']:
        if deployments:
            raise PinError('The pin disables the dashboard API, but the render has Deployment ' + DEPLOYMENT)
        return 'dashboard API disabled on prod (pin enabled=false): not rendered'
    if len(deployments) != 1:
        raise PinError('Expected one Deployment %s in the render, found %d' % (DEPLOYMENT, len(deployments)))
    containers = deployments[0]['spec']['template']['spec']['containers']
    if [c.get('name') for c in containers] != [CONTAINER]:
        raise PinError('Deployment %s must have the single container %s' % (DEPLOYMENT, CONTAINER))
    if containers[0].get('image') != image_ref(pin):
        raise PinError('Rendered image %r is not the pinned %r' % (containers[0].get('image'), image_ref(pin)))
    env = {}
    for item in containers[0].get('env') or []:
        if item.get('name', '').startswith('AUTH_'):
            if item['name'] in env:
                raise PinError('%s is set twice' % item['name'])
            env[item['name']] = item.get('value')
    if set(env) != set(RENDERED_AUTH):
        raise PinError('Rendered auth settings %s, expected exactly %s' % (sorted(env), sorted(RENDERED_AUTH)))
    for name, pattern in RENDERED_AUTH.items():
        if not isinstance(env[name], str) or not pattern.fullmatch(env[name]):
            raise PinError('%s renders as %r, not the prod trust setting' % (name, env[name]))
    if _named(documents, 'VirtualService', DEPLOYMENT):
        raise PinError('The dashboard API must not be routed: its only client is the in-cluster dashboards BFF')
    services = _named(documents, 'Service', DEPLOYMENT)
    if len(services) != 1 or services[0]['spec'].get('type', 'ClusterIP') != 'ClusterIP':
        raise PinError('Expected one ClusterIP Service ' + DEPLOYMENT)
    return 'dashboard API renders %s with prod auth, ClusterIP only' % image_ref(pin)


def check_live(pin, deployment, pods):
    """What prod runs after the upgrade: the Deployment's image and every ready pod's pulled digest are the pin's."""
    if not pin['enabled']:
        if deployment:
            raise PinError('The pin disables the dashboard API, but prod runs Deployment ' + DEPLOYMENT)
        return 'dashboard API not deployed on prod, as pinned'
    if not deployment:
        raise PinError('Prod has no Deployment ' + DEPLOYMENT)
    containers = deployment['spec']['template']['spec']['containers']
    image = [c.get('image') for c in containers if c.get('name') == CONTAINER]
    if image != [image_ref(pin)]:
        raise PinError('Prod Deployment image %r is not the pinned %r' % (image, image_ref(pin)))
    status = deployment.get('status') or {}
    wanted = deployment['spec'].get('replicas', 1)
    if status.get('updatedReplicas') != wanted or status.get('readyReplicas') != wanted:
        raise PinError('Rollout incomplete: %s of %s replicas updated and ready' % (status.get('readyReplicas'), wanted))
    running = []
    for pod in pods.get('items', []):
        if (pod.get('metadata') or {}).get('deletionTimestamp'):
            continue
        for container in (pod.get('status') or {}).get('containerStatuses') or []:
            if container.get('name') == CONTAINER:
                running.append(container)
    if len(running) != wanted:
        raise PinError('Expected %d running %s containers, found %d' % (wanted, CONTAINER, len(running)))
    for container in running:
        if not str(container.get('imageID', '')).endswith('@' + pin['image']['digest']) or not container.get('ready'):
            raise PinError('A pod runs %r (ready=%s), not the pinned digest' % (container.get('imageID'), container.get('ready')))
    return 'prod runs %s on %d ready pod(s)' % (pin['image']['digest'], wanted)


def write_pin(registry, digest, main_commit, main_tree, built_from, uat_image, now=None):
    pin = {
        'component': COMPONENT,
        'sourceRepository': SOURCE,
        'sourceBranch': BRANCH,
        'enabled': True,
        'sourceCommit': main_commit,
        'sourceTree': main_tree,
        'builtFrom': built_from,
        'image': {'repository': registry + '/' + IMAGE_PATH, 'tag': 'main-' + main_commit[:12], 'digest': digest},
        'promotedFrom': {
            'environment': 'staging',
            'image': uat_image,
            'observedAt': (now or datetime.datetime.now(datetime.timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ'),
        },
    }
    return validate(pin)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pin', type=Path, default=PIN)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('check')
    commands.add_parser('values').add_argument('output', type=Path)
    commands.add_parser('check-render').add_argument('render', type=Path)
    live = commands.add_parser('check-live')
    live.add_argument('deployment', help="kubectl get deployment -o json output, or - when the Deployment is absent")
    live.add_argument('pods', type=Path)
    write = commands.add_parser('write-pin')
    for name in ('registry', 'digest', 'main-commit', 'main-tree', 'built-from', 'uat-image'):
        write.add_argument('--' + name, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'write-pin':
            print(json.dumps(write_pin(args.registry, args.digest, args.main_commit, args.main_tree,
                                       args.built_from, args.uat_image), indent=2))
            return 0
        pin = load(args.pin)
        if args.command == 'check':
            print('PASS: ' + ('%s from %s@%s' % (image_ref(pin), BRANCH, pin['sourceCommit'][:12]) if pin['enabled']
                              else 'dashboard API disabled on prod'))
        elif args.command == 'values':
            args.output.write_text(yaml.safe_dump(values(pin), sort_keys=False), encoding='utf-8')
        elif args.command == 'check-render':
            print('PASS: ' + check_render(pin, args.render.read_text(encoding='utf-8')))
        elif args.command == 'check-live':
            deployment = None if args.deployment == '-' else json.loads(Path(args.deployment).read_text(encoding='utf-8'))
            pods = json.loads(args.pods.read_text(encoding='utf-8'))
            print('PASS: ' + check_live(pin, deployment, pods))
    except PinError as error:
        print('STOP: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
