"""The Farmer dashboard UI on prod (ATI): one immutable image, promoted from oan_farmerregistry_dashboard `main`.

Unlike the dashboard API, the UI is a release of its own: farmer-registry-dashboard in namespace farmer, the chart
staging runs (oan-helm repository/farmer-registry-dashboard-<version>.tgz, pinned here by commit URL and sha256).
Prod receives it only through the gated operator job: prod-dry-run / prod-deploy run ci/deploy/deploy-prod.sh, which
ends with ci/deploy/deploy-prod-dashboard-ui.sh. The pin ci/deploy/dashboard-ui-prod.json names the image, written by
ci/dashboard/promote-ui-main.sh after it has proved three things:

  1. the image is the one UAT (staging) runs, by digest;
  2. its org.opencontainers.image.revision commit has the same git tree as the head of the dashboard repository's
     `main` (main changes only through a staging -> main merge commit; that repository's ci/check_promotion.sh
     holds main to it);
  3. the same digest is in ECR under eoan/farmer-registry/dashboard-ui:main-<main commit 12> (copied, never rebuilt).

Commands (all offline except where a file produced by kubectl or helm is passed in):

  python3 ci/deploy/dashboard_ui_prod.py check                    # the pin is well formed
  python3 ci/deploy/dashboard_ui_prod.py chart                    # "<url> <sha256> <version>" of the pinned chart
  python3 ci/deploy/dashboard_ui_prod.py values <out.yaml>        # the image layer, applied after the prod values
  python3 ci/deploy/dashboard_ui_prod.py check-render <render>    # helm template output matches the pin and prod
  python3 ci/deploy/dashboard_ui_prod.py check-live <deploy.json|-> <pods.json>   # what prod runs matches the pin
  python3 ci/deploy/dashboard_ui_prod.py write-pin --registry R --digest D --main-commit C --main-tree T \
          --built-from B --uat-image I                            # the pin promote-ui-main.sh proposes
"""
import argparse
import datetime
import json
from pathlib import Path
import re
import sys

import dashboard_api_prod as api
from dashboard_api_prod import PinError, SHA, DIGEST, REGISTRY, UAT_IMAGE, _documents, _named

PIN = Path(__file__).with_name('dashboard-ui-prod.json')
COMPONENT = 'farmer-registry-dashboard-ui'
SOURCE = 'https://github.com/Centre-for-Open-Societal-Systems/oan_farmerregistry_dashboard.git'
BRANCH = 'main'
RELEASE = 'farmer-registry-dashboard'
NAMESPACE = 'farmer'
CONTAINER = 'dashboard'
IMAGE_PATH = 'eoan/farmer-registry/dashboard-ui'
CHART_NAME = 'farmer-registry-dashboard'
CHART_URL = re.compile(r'https://raw\.githubusercontent\.com/Centre-for-Open-Societal-Systems/oan-helm/[0-9a-f]{40}'
                       r'/repository/farmer-registry-dashboard-(\d+\.\d+\.\d+)\.tgz')
HOST = re.compile(r'[a-z0-9-]+-oan\.ati\.gov\.et')
GATEWAY = 'istio-system/oan'


def load(path=PIN):
    return validate(json.loads(Path(path).read_text(encoding='utf-8')))


def validate(pin):
    """The pin names the dashboard main branch and one chart by commit and sha256; enabled, one promoted image."""
    if pin.get('component') != COMPONENT or pin.get('sourceRepository') != SOURCE or pin.get('sourceBranch') != BRANCH:
        raise PinError('The prod dashboard UI pin must name %s, branch %s' % (SOURCE, BRANCH))
    chart = pin.get('chart') or {}
    url = CHART_URL.fullmatch(str(chart.get('url', '')))
    if (set(chart) != {'name', 'version', 'url', 'sha256'} or chart['name'] != CHART_NAME or not url
            or url.group(1) != chart['version'] or not re.fullmatch(r'[0-9a-f]{64}', str(chart['sha256']))):
        raise PinError('chart needs name %s, version, an oan-helm URL at a full commit for that version, and sha256'
                       % CHART_NAME)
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


def require_api(pin, api_pin):
    """The UI's only data source is the registry's dashboard API: no UI on prod without it."""
    if pin['enabled'] and not api_pin['enabled']:
        raise PinError('The dashboard UI needs the dashboard API on prod: enable ci/deploy/dashboard-api-prod.json first')


def image_ref(pin):
    """As the chart renders it: <repository>:<tag>@<digest> (its image.tag carries the digest)."""
    return '%s:%s@%s' % (pin['image']['repository'], pin['image']['tag'], pin['image']['digest'])


def values(pin):
    """The image layer, applied after helm/environments/prod/farmer-dashboard.yaml. Only for an enabled pin."""
    if not pin['enabled']:
        raise PinError('The pin disables the dashboard UI: there is nothing to deploy')
    return {'image': {'repository': pin['image']['repository'],
                      'tag': '%s@%s' % (pin['image']['tag'], pin['image']['digest'])}}


def _env(container):
    return {item.get('name'): item.get('value') for item in container.get('env') or []}


def check_render(pin, text):
    """The rendered release: the pinned image everywhere, prod hosts and IAM, ATI's Gateway, no default grants."""
    if not pin['enabled']:
        raise PinError('The pin disables the dashboard UI: there is nothing to render')
    documents = _documents(text)
    deployments = _named(documents, 'Deployment', RELEASE)
    if len(deployments) != 1:
        raise PinError('Expected one Deployment %s in the render, found %d' % (RELEASE, len(deployments)))
    containers = deployments[0]['spec']['template']['spec']['containers']
    if [c.get('name') for c in containers] != [CONTAINER]:
        raise PinError('Deployment %s must have the single container %s' % (RELEASE, CONTAINER))
    # With ATI's ecr-creds (no ECR refresh jobs), every container of the release (the server, the IAM setup and the
    # smoke hooks) runs the dashboard image: all of them must run the pin.
    for document in documents:
        spec = (((document.get('spec') or {}).get('template') or {}).get('spec') or {})
        for container in (spec.get('initContainers') or []) + (spec.get('containers') or []):
            if container.get('image') != image_ref(pin):
                raise PinError('%s %s runs %r, not the pinned %r' % (document['kind'], document['metadata']['name'],
                                                                      container.get('image'), image_ref(pin)))
    env = _env(containers[0])
    for name, pattern in (('PUBLIC_URL', r'https://' + HOST.pattern), ('IAM_URL', r'https://staff-iam-oan\.ati\.gov\.et'),
                          ('COOKIE_DOMAIN', r'\.ati\.gov\.et'), ('AUTH_ENABLED', r'true'),
                          ('DASHBOARD_API_AUTH', r'client-credentials'),
                          ('DASHBOARD_API_URL', r'http://farmer-registry-dashboard-api')):
        if not isinstance(env.get(name), str) or not re.fullmatch(pattern, env[name]):
            raise PinError('%s renders as %r, not the prod setting' % (name, env.get(name)))
    for document in documents:
        if document.get('kind') == 'Job':
            for container in document['spec']['template']['spec'].get('containers') or []:
                if _env(container).get('GRANT_USERS', '').strip():
                    raise PinError('Prod grants the dashboard role to no one on deploy (iamSetup.grantUsers)')
    if [d for d in documents if d.get('kind') in ('Gateway', 'CronJob')]:
        raise PinError('Prod uses ATI\'s Gateway and ecr-creds: the release must create no Gateway or ECR CronJob')
    routes = [d for d in documents if d.get('kind') == 'VirtualService']
    if len(routes) != 1 or routes[0]['spec'].get('gateways') != [GATEWAY] \
            or not all(HOST.fullmatch(h) for h in routes[0]['spec'].get('hosts') or ['']):
        raise PinError('Expected one VirtualService on %s for a <name>-oan.ati.gov.et host' % GATEWAY)
    return 'dashboard UI renders %s on %s' % (image_ref(pin), routes[0]['spec']['hosts'][0])


def check_live(pin, deployment, pods):
    """What prod runs: the Deployment's image and every ready pod's pulled digest are the pin's."""
    if not pin['enabled']:
        return 'dashboard UI not delivered by this pin (enabled=false); release left as it is'
    if not deployment:
        raise PinError('Prod has no Deployment ' + RELEASE)
    containers = deployment['spec']['template']['spec']['containers']
    if [c.get('image') for c in containers if c.get('name') == CONTAINER] != [image_ref(pin)]:
        raise PinError('Prod Deployment %s does not run the pinned %s' % (RELEASE, image_ref(pin)))
    status = deployment.get('status') or {}
    wanted = deployment['spec'].get('replicas', 1)
    if status.get('updatedReplicas') != wanted or status.get('readyReplicas') != wanted:
        raise PinError('Rollout incomplete: %s of %s replicas updated and ready' % (status.get('readyReplicas'), wanted))
    running = [c for p in pods.get('items', []) if not (p.get('metadata') or {}).get('deletionTimestamp')
               for c in (p.get('status') or {}).get('containerStatuses') or [] if c.get('name') == CONTAINER]
    if len(running) != wanted:
        raise PinError('Expected %d running %s containers, found %d' % (wanted, CONTAINER, len(running)))
    for container in running:
        if not str(container.get('imageID', '')).endswith('@' + pin['image']['digest']) or not container.get('ready'):
            raise PinError('A pod runs %r (ready=%s), not the pinned digest' % (container.get('imageID'), container.get('ready')))
    return 'prod runs %s on %d ready pod(s)' % (pin['image']['digest'], wanted)


def write_pin(registry, digest, main_commit, main_tree, built_from, uat_image, now=None, base=None):
    pin = {key: value for key, value in (base or load()).items() if key in ('component', 'sourceRepository',
                                                                            'sourceBranch', 'chart')}
    pin.update({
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
    })
    return validate(pin)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--pin', type=Path, default=PIN)
    parser.add_argument('--api-pin', type=Path, default=api.PIN)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('check')
    commands.add_parser('chart')
    commands.add_parser('enabled')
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
            require_api(pin, api.load(args.api_pin))
            print('PASS: ' + ('%s from %s@%s' % (image_ref(pin), BRANCH, pin['sourceCommit'][:12]) if pin['enabled']
                              else 'dashboard UI not delivered to prod (enabled=false)'))
        elif args.command == 'chart':
            print('%s %s %s' % (pin['chart']['url'], pin['chart']['sha256'], pin['chart']['version']))
        elif args.command == 'enabled':
            print(str(pin['enabled']).lower())
        elif args.command == 'values':
            import yaml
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
