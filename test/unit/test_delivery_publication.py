"""Every develop build publishes the images and deploys them; fresh-install stays a deliberate choice."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def module(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


delivery = module("delivery", "ci/delivery.py")
worker = module("worker_probe", "ci/validation/check_native_worker_save.py")
ECR = "123456789012.dkr.ecr.ap-south-1.amazonaws.com"
COMMIT = "abcdef012345" + "b" * 28
TAG = "0.0.0-develop.42"
names = module("image_names", "ci/deploy/image_names.py")
COMPONENTS = ("staff-api", "partner-api", "celery", "db-seed", "sanity-tests", "staff-ui")


@pytest.mark.parametrize("environment", [{}, {"DELIVERY_ACTION": ""}, {"DELIVERY_ACTION": "publish-only"}])
def test_first_build_or_a_stale_parameter_definition_deploys(environment):
    # A branch-index build has no parameter yet, and a build started before the button was removed still
    # offers the retired publish-only choice: both mean the default, deploy.
    assert delivery.action(environment) == "deploy"


@pytest.mark.parametrize("selected", ["deploy", "fresh-install"])
def test_delivery_actions_are_the_two_choices(selected):
    assert delivery.action({"DELIVERY_ACTION": selected}) == selected
    assert delivery.ACTIONS == ("deploy", "fresh-install")


@pytest.mark.parametrize("environment", [
    {"DELIVERY_ACTION": "automatic"},
    {"DELIVERY_ACTION": "Deploy"},
    {"DELIVERY_ACTION": "preserve-upgrade"},
    {"DELIVERY_ACTION": "reset"},
])
def test_unknown_actions_are_rejected(environment):
    with pytest.raises(ValueError):
        delivery.action(environment)


@pytest.fixture
def published(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "service-outcomes/registry-images.tsv"
    path.parent.mkdir()
    path.write_text("".join(f"{component}\t{ECR}/{names.repository(component)}:{TAG}\tsha256:{'c' * 64}\n"
                            for component in COMPONENTS), encoding="utf-8")
    return {"ECR_REGISTRY": ECR, "IMAGE_TAG": TAG, "SOURCE_COMMIT": COMMIT,
            "DELIVERY_ACTION": "deploy"}, path


def test_publication_receipt_records_all_digests_and_no_deployment_claim(published):
    environment, _ = published
    result = delivery.publication(environment)
    assert result["sourceCommit"] == COMMIT
    assert set(result["images"]) == set(COMPONENTS)
    assert result["verification"] == "immutable-images-published"
    assert result["deployment"] == "not-attempted-by-publication"
    assert result["acceptance"] == "pending-live-application-checks"
    assert "cluster" not in json.dumps(result)


@pytest.mark.parametrize("defect", ["missing", "duplicate", "digest", "repository", "legacy", "tag", "source"])
def test_receipt_rejects_incomplete_or_mismatched_build_provenance(published, defect):
    environment, path = published
    content = path.read_text()
    if defect == "missing":
        content = "\n".join(content.splitlines()[:-1])
    elif defect == "duplicate":
        content += content.splitlines()[0] + "\n"
    elif defect == "digest":
        content = content.replace("sha256:", "unverified:")
    elif defect == "repository":
        content = content.replace("/eoan/farmer-registry/", "/eoan/another/")
    elif defect == "legacy":                                       # pushed under the names before eoan
        content = content.replace(names.repository("celery"), "openg2p/farmer-registry/celery")
    elif defect == "tag":                                          # the commit12 tag of the names before eoan
        content = content.replace(TAG, COMMIT[:12])
        environment["IMAGE_TAG"] = COMMIT[:12]
    else:
        # The tag is the build number now, so the commit is checked for its form: a full SHA.
        environment["SOURCE_COMMIT"] = COMMIT[:12]
    path.write_text(content)
    with pytest.raises(ValueError):
        delivery.publication(environment)


def test_every_cluster_or_optional_stage_runs_for_develop_only():
    pipeline = (ROOT / "ci/pipelines/dev.groovy").read_text()
    for stage, actions in (("Deploy (registry)", "env.DELIVERY_ACTION in ['deploy', 'fresh-install']"),
                           ("Build (services)", "env.DELIVERY_ACTION == 'deploy'"),
                           ("Deploy (services)", "env.DELIVERY_ACTION == 'deploy'")):
        definition = pipeline.split("stage('" + stage + "')", 1)[1].split("steps {", 1)[0]
        assert actions in definition
        assert "branch 'develop'" in definition
        assert "not { changeRequest() }" in definition
    publication = pipeline.split("stage('Publish')", 1)[1].split("steps {", 1)[0]
    assert "branch 'develop'" in publication and "not { changeRequest() }" in publication
    assert "DELIVERY_ACTION" not in publication
    assert "(env.COORDINATE_SERVICES ?: 'true') != 'false'" in pipeline
    assert "ci-output/native-worker-save/**" in pipeline
    assert "check_native_worker_save.py" in (ROOT / "ci/build/images.sh").read_text()
    operator = (ROOT / "ci/pipelines/operator.groovy").read_text()
    assert "'fresh-install'" in operator and "submitter: 'admin'" in operator
    assert "publish-only" not in operator
    assert "RESET_ACTION" not in pipeline


def test_agristack_has_its_own_ordered_pipeline_and_only_its_deploy_target():
    pipeline = (ROOT / "ci/pipelines/agristack.groovy").read_text()
    stages = ["Test", "Build", "Checks green", "Publish images", "Package chart", "Publish chart", "Deploy"]
    positions = [pipeline.index("stage('" + stage + "')") for stage in stages]
    assert positions == sorted(positions) and pipeline.count("stage('") == len(stages)
    assert "REQUIRE_DEVELOP_CHECKS=1" in pipeline
    assert "catchError" not in pipeline
    assert pipeline.count("agent { label '!oan-ci-deploy && !ati-prod-deploy' }") == 2
    before, deploy = pipeline.split("stage('Deploy')", 1)
    assert "kubeconfig" not in before.lower() and "deploy-agristack.sh" not in before
    assert "environment name: 'DEPLOYS', value: 'true'" in deploy and "beforeAgent true" in deploy
    assert "unstash 'agristack-built-chart'" in deploy
    assert deploy.count("credentialsId:") == 1 and "file(credentialsId: 'agristack-kubeconfig'" in deploy
    assert "bash ci/deploy/deploy-agristack.sh farmer-registry agristack farmer.yaml" in deploy
    publishing, deploying = worker.JENKINS_JOBS["develop_agristack"]
    assert "def deploys = env.JOB_NAME == '" + deploying + "'\n" in pipeline
    assert publishing not in pipeline
    for other_target in ("farmer-dev-kubeconfig", "staging-farmer-kubeconfig", "prod-farmer-kubeconfig",
                         "farmer-new-dev-backup-ssh", "deploy-dev.sh", "deploy-prod.sh", "10.0.1."):
        assert other_target not in pipeline
    assert "env.BRANCH_NAME == 'develop_agristack' && !env.CHANGE_ID ? 'agristack' : 'dev'" in (ROOT / "Jenkinsfile").read_text()
    for name in ("dev", "staging", "main", "operator"):
        assert "agristack" not in (ROOT / "ci/pipelines" / (name + ".groovy")).read_text().lower()
    packaging = (ROOT / "ci/packaging/Dockerfile").read_text()
    assert "ARG HELM_VERSION=v3.16.4" in packaging and "sha256sum --check" in packaging
    assert (ROOT / "ci/validation/Dockerfile").read_text() == \
        "FROM python:3.12-slim\nCOPY requirements.txt /tmp/requirements.txt\nRUN pip install --no-cache-dir -r /tmp/requirements.txt\nENV PYTHONDONTWRITEBYTECODE=1\nWORKDIR /repo\n"
    build_workflow = (ROOT / ".github/workflows/build.yml").read_text()
    checks_workflow = (ROOT / ".github/workflows/checks.yml").read_text()
    assert "branches: [develop, develop_agristack, 'deploy/**']" in build_workflow
    assert 'branches: ["**", "!dependabot/**"]' in checks_workflow
    connector = (ROOT / "ci/deploy/connector-staging.sh").read_text()
    assert "PROMOTION_TAG_PATTERN='^[0-9]+\\.[0-9]+\\.[0-9]+-(rc|staging|agristack)\\.[0-9]+$'" in connector


def test_deploy_agristack_script_rejects_wrong_or_ambiguous_inputs_and_runs_pinned_helm(tmp_path):
    import os
    import subprocess

    if os.name != "posix":
        pytest.skip("deploy shell harness runs on Linux CI; this host has no POSIX shell")

    script = ROOT / "ci/deploy/deploy-agristack.sh"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    calls = tmp_path / "docker-calls"
    curl = bindir / "curl"
    curl.write_text("""#!/bin/sh
while [ $# -gt 0 ]; do
  if [ "$1" = -o ]; then output=$2; shift 2; else url=$1; shift; fi
done
printf '%s\\n' "$url" > "$output"
""", encoding="utf-8")
    git = bindir / "git"
    git.write_text("#!/bin/sh\nprintf '0123456789abcdef0123456789abcdef01234567\\trefs/heads/main\\n'\n", encoding="utf-8")
    git.chmod(0o755)
    docker = bindir / "docker"
    docker.write_text("""#!/bin/sh
printf '%s\\n' \"$*\" >> \"$DOCKER_CALLS\"
case \" $* \" in *' upgrade '*) [ \"${DOCKER_FAIL_UPGRADE:-0}\" = 0 ] ;; *) exit 0 ;; esac
""", encoding="utf-8")
    curl.chmod(0o755)
    docker.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    (work / "built-chart").mkdir()
    archive = work / "built-chart/chart.tgz"
    archive.write_bytes(b"chart")
    kubeconfig = tmp_path / "kubeconfig"
    good_server = "apiVersion: v1\nclusters:\n- cluster:\n    server: https://10.0.1.170:6443\n"

    def run(config=good_server, archives=1, extra=None):
        kubeconfig.write_text(config, encoding="utf-8")
        for item in (work / "built-chart").glob("*.tgz"):
            item.unlink()
        for number in range(archives):
            (work / "built-chart" / ("chart-%s.tgz" % number)).write_bytes(b"chart")
        env = {**os.environ, "PATH": str(bindir) + os.pathsep + os.environ["PATH"],
               "KUBECONFIG": str(kubeconfig), "DOCKER_CALLS": str(calls), **(extra or {})}
        return subprocess.run(["bash", str(script).replace("\\", "/"), "farmer-registry", "agristack", "farmer.yaml"], cwd=work,
                              env=env, text=True, capture_output=True)

    assert run(config="apiVersion: v1\nclusters:\n- cluster:\n    server: https://other.invalid:6443\n").returncode != 0
    assert run(config=good_server + "- cluster:\n    server: https://10.0.1.170:6443\n").returncode != 0
    assert run(archives=0).returncode != 0
    assert run(archives=2).returncode != 0
    calls.unlink(missing_ok=True)
    result = run()
    assert result.returncode == 0, result.stderr
    command = calls.read_text(encoding="utf-8")
    assert "alpine/helm:3.19.0 upgrade --install farmer-registry built-chart/chart-0.tgz -n agristack -f " in command
    assert "--wait --timeout 20m" in command
    assert "HOME=/tmp" in command and ":/kubeconfig:ro" in command
    assert "0123456789abcdef0123456789abcdef01234567" in result.stdout
    calls.unlink()
    failed = run(extra={"DOCKER_FAIL_UPGRADE": "1"})
    assert failed.returncode != 0
    assert "status farmer-registry -n agristack" in calls.read_text(encoding="utf-8")


def test_develop_registers_delivery_choice_without_requiring_a_parameter_value():
    pipeline = (ROOT / "ci/pipelines/dev.groovy").read_text()
    setup = pipeline.split("pipeline {", 1)[0]
    assert "if (!operatorRun && env.BRANCH_NAME == 'develop' && !env.CHANGE_ID)" in setup
    assert "properties([parameters([" in setup
    assert "choice(name: 'DELIVERY_ACTION', choices: ['deploy', 'fresh-install']" in setup
    assert "params." not in pipeline
    assert "python3 ci/delivery.py action" in pipeline
    operator = (ROOT / "ci/pipelines/operator.groovy").read_text()
    assert "if (env.BRANCH_NAME == 'develop') {\n        delivery.call(true)" in operator


def test_fresh_install_runs_only_its_own_script_with_the_backup_key():
    pipeline = (ROOT / "ci/pipelines/dev.groovy").read_text()
    deploy = pipeline.split("stage('Deploy (registry)')", 1)[1].split("stage('Build (services)')", 1)[0]
    fresh = deploy.split("if (env.DELIVERY_ACTION == 'fresh-install')", 1)[1].split("} else {", 1)[0]
    assert "farmer-new-dev-backup-ssh" in fresh and "ci/deploy/fresh-install-dev.sh" in fresh
    assert fresh.index("ci/deploy/fresh-install-dev.sh") < fresh.index(
        "LOAD_SAMPLE_DATA=true bash ci/deploy/sample-data-summary.sh"
    )
    assert "deploy-dev.sh" not in fresh
    assert "ci/deploy/fresh-install-dev.sh" not in deploy.split("} else {", 1)[1]


JENKINS = {"JENKINS_URL": "https://jenkins.oanstaging.com/", "JOB_NAME": "OAN Registries/farmer-registry/develop",
           "BRANCH_NAME": "develop", "BUILD_NUMBER": "30"}


def test_native_worker_probe_accepts_existing_hosted_ci_and_jenkins_only():
    assert worker.permitted_ci("linux", {"GITHUB_ACTIONS": "true"})
    assert worker.permitted_ci("linux", JENKINS)
    assert not worker.permitted_ci("win32", JENKINS)
    assert not worker.permitted_ci("linux", {})


def test_native_worker_probe_accepts_the_main_job_that_builds_for_prod():
    # main runs ci/build/images.sh in ci/pipelines/main.groovy, which builds and deploys prod.
    assert worker.permitted_ci("linux", {**JENKINS, "JOB_NAME": "OAN Registries/farmer-registry/main", "BRANCH_NAME": "main"})


@pytest.mark.parametrize("job", worker.JENKINS_JOBS["develop_agristack"])
def test_native_worker_probe_accepts_the_agristack_jobs_for_their_branch_only(job):
    assert worker.permitted_ci("linux", {**JENKINS, "JOB_NAME": job, "BRANCH_NAME": "develop_agristack"})
    assert not worker.permitted_ci("linux", {**JENKINS, "JOB_NAME": job, "BRANCH_NAME": "develop"})


@pytest.mark.parametrize("key,value", [
    ("JENKINS_URL", ""), ("JOB_NAME", "another/job"), ("JOB_NAME", "Gen2-Package/farmer-registry/develop"),
    ("BRANCH_NAME", "staging"),
    ("BUILD_NUMBER", ""), ("BUILD_NUMBER", "latest"), ("CHANGE_ID", "124"),
])
def test_native_worker_probe_rejects_other_jobs_and_local_fallback(key, value):
    assert not worker.permitted_ci("linux", {**JENKINS, key: value})


def test_the_chart_the_build_packaged_is_the_one_it_deploys_and_publishes():
    pipeline = (ROOT / "ci/pipelines/dev.groovy").read_text()
    packaged = pipeline.split("stage('Package chart')", 1)[1].split("stage('Deploy (package)')", 1)[0]
    assert "ci/deploy/package_chart.py package" in packaged and "stash name: 'built-chart'" in packaged
    assert "catchError" not in packaged                            # no chart, no deploy
    deploy = pipeline.split("stage('Deploy (registry)')", 1)[1].split("stage('Build (services)')", 1)[0]
    assert "unstash 'built-chart'" in deploy and deploy.count('export BUILT_CHART_DIR="$PWD/built-chart"') == 2
    publish = pipeline.split("stage('Publish chart')", 1)[1].split("    post {", 1)[0]
    assert "unstash 'built-chart'" in publish and "ci/deploy/package_chart.py publish" in publish
    assert "Propose chart pin update" not in pipeline


def test_the_built_chart_is_refused_outside_dev():
    for name in ("deploy-rc.sh", "fresh-install-dev.sh"):
        shell = (ROOT / "ci/deploy" / name).read_text()
        assert 'test "${DELIVERY_ENVIRONMENT:-dev}" = dev' in shell and "OAN_BUILT_CHART_PIN" in shell


def test_a_failed_deploy_never_reaches_chart_publication():
    # Declarative pipelines skip later stages once the build has failed; the registry deploy has no catchError.
    pipeline = (ROOT / "ci/pipelines/dev.groovy").read_text()
    deploy = pipeline.split("stage('Deploy (registry)')", 1)[1].split("stage('Build (services)')", 1)[0]
    assert "catchError" not in deploy


def test_the_chart_version_is_the_image_tag_of_init_yaml():
    import sys
    sys.path.insert(0, str(ROOT / "ci/deploy"))
    package = module("package_chart", "ci/deploy/package_chart.py")
    version = names.chart_version()
    assert package.chart_version({"IMAGE_TAG": version + "-develop.57"}) == version + "-develop.57"
    for tag in ("0.0.0-develop.57" if version != "0.0.0" else "9.9.9-develop.57", "abcdef012345", version + "-develop"):
        with pytest.raises(ValueError):
            package.chart_version({"IMAGE_TAG": tag})


def test_a_main_build_is_packaged_for_prod(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "ci/deploy"))
    package = module("package_chart", "ci/deploy/package_chart.py")
    assert package.target_environment({"BRANCH_NAME": "main"}) == ("prod", "environments/ati/values/farmer.yaml")
    assert package.target_environment({"BRANCH_NAME": "develop"}) == ("dev", "environments/dev/values/farmer.yaml")
    archive = tmp_path / "chart.tgz"
    archive.write_bytes(b"chart")
    version = names.chart_version() + "-main.3"
    assert package.pin(archive, version, {"BRANCH_NAME": "main"})["environment"] == "prod"
    assert package.pin(archive, version)["environment"] == "dev"


def test_the_charts_own_values_take_the_image_addresses_of_the_build():
    images = module("release_images_of_the_chart", "ci/deploy/release_images.py")
    text = (ROOT / "helm/openg2p-farmer-registry/values.yaml").read_text(encoding="utf-8")
    tags = images.wanted(names.chart_version() + "-develop.7",
                         dict.fromkeys(images.COMPONENTS, "sha256:" + "a" * 64))
    repositories = images.expected_repositories("registry.example.invalid")
    rewritten = images.rewrite_values(text, tags, repositories)
    for repository in repositories.values():
        assert "repository: " + repository + "\n" in rewritten


def test_open_agri_stack_chart_omits_the_new_dev_values_overlay_annotation():
    package = module("package_chart_annotations", "ci/deploy/package_chart.py")
    source = {"SOURCE_COMMIT": COMMIT, "BRANCH_NAME": "develop_agristack"}
    assert package.target_environment(source) == ("agristack", "environments/agristack/values/farmer.yaml")
    assert package.chart_annotations(source)["oan.org/release-namespace"] == "agristack"
    assert package.chart_annotations({**source, "BRANCH_NAME": "develop"})["oan.org/release-namespace"] == "farmer"
    assert "oan.org/values-overlay" not in package.chart_annotations(source)
    assert package.chart_annotations({**source, "BRANCH_NAME": "develop"})["oan.org/values-overlay"] == \
        "environments/dev/values/farmer.yaml"
