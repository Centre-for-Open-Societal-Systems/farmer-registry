// Branch develop_agristack: publish images and chart, then install that chart on the Open Agri Stack server.
def call() {
pipeline {
    agent any
    options {
        skipDefaultCheckout(true)
        disableConcurrentBuilds()
        retry(count: 2, conditions: [agent(), nonresumable()])
        timestamps()
        // Checks may wait 30 minutes, and deployment itself can take 20 minutes.
        timeout(time: 120, unit: 'MINUTES')
    }
    environment {
        AWS_REGION = 'ap-south-1'
        OAN_HELM_FORK_CRED_ID = 'oan-helm-fork-token'
    }
    stages {
        stage('Test') {
            steps {
                checkout scm
                dir('service-outcomes') { deleteDir() }
                script {
                    def commit = sh(returnStdout: true, script: 'git rev-parse --verify HEAD').trim()
                    if (!(commit ==~ /[0-9a-f]{40}/)) {
                        error('Could not resolve the checked-out Git commit')
                    }
                    // Only the job in this folder deploys. In any other job the pipeline ends with the published chart.
                    def deploys = env.JOB_NAME == 'Open Agri Stack/farmer-registry/develop_agristack'
                    env.DEPLOYS = deploys ? 'true' : 'false'
                    // Published tags are never overwritten, and the deploying job counts its builds from 1 again:
                    // 1000 keeps its tags apart from those the publishing job made before it.
                    env.TAG_NUMBER = "${env.BUILD_NUMBER.toInteger() + (deploys ? 1000 : 0)}"
                    env.IMAGE_TAG = sh(returnStdout: true,
                        script: 'python3 ci/deploy/image_names.py tag "$BRANCH_NAME" "$TAG_NUMBER"').trim()
                    env.SOURCE_COMMIT = commit
                }
                sh '''
                    set -eu
                    docker build -t "oan-ci/validation:$IMAGE_TAG" ci/validation
                    docker run --rm --user "$(id -u):$(id -g)" \
                      -v "$PWD:/repo:ro" "oan-ci/validation:$IMAGE_TAG" \
                      bash ci/validation/validate.sh
                '''
            }
        }
        stage('Build') {
            steps {
                sh 'set -eu; bash ci/build/images.sh "$IMAGE_TAG"'
            }
        }
        stage('Checks green') {
            steps {
                withCredentials([usernamePassword(credentialsId: "${OAN_HELM_FORK_CRED_ID}", usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
                    sh 'REQUIRE_DEVELOP_CHECKS=1 bash ci/deploy/require-green-checks.sh Centre-for-Open-Societal-Systems/farmer-registry "$SOURCE_COMMIT"'
                }
            }
        }
        stage('Publish images') {
            steps {
                withCredentials([[$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'aws-ecr-creds']]) {
                    script {
                        env.ECR_REGISTRY = sh(returnStdout: true, script: '''
                          set +x
                          account=$(aws sts get-caller-identity --query Account --output text)
                          case "$account" in *[!0-9]*|'') exit 1 ;; esac
                          test "${#account}" = 12
                          printf '%s.dkr.ecr.%s.amazonaws.com' "$account" "$AWS_REGION"
                        ''').trim()
                    }
                    sh 'bash ci/build/publish-images.sh'
                    stash name: 'image-digests', includes: 'service-outcomes/registry-images.tsv'
                }
            }
        }
        stage('Package chart') {
            agent { label '!oan-ci-deploy && !ati-prod-deploy' }
            options { timeout(time: 15, unit: 'MINUTES') }
            steps {
                checkout scm
                sh 'mkdir -p service-outcomes && rm -f service-outcomes/registry-images.tsv'
                unstash 'image-digests'
                script {
                    def subject = sh(returnStdout: true, script: 'git log -1 --pretty=%s').trim()
                    withEnv(["COMMIT_SUBJECT=${subject}"]) {
                        sh '''
                          set -eu
                          docker build -t "oan-ci/chart-packaging:$IMAGE_TAG" ci/packaging
                          docker run --rm --user "$(id -u):$(id -g)" \
                            -v "$PWD:/repo" -w /repo \
                            -e HOME=/tmp -e IMAGE_TAG -e SOURCE_COMMIT -e ECR_REGISTRY -e BRANCH_NAME -e COMMIT_SUBJECT \
                            "oan-ci/chart-packaging:$IMAGE_TAG" python ci/deploy/package_chart.py package
                        '''
                    }
                }
                stash name: 'agristack-built-chart', includes: 'built-chart/**'
            }
        }
        stage('Publish chart') {
            agent { label '!oan-ci-deploy && !ati-prod-deploy' }
            options { timeout(time: 15, unit: 'MINUTES') }
            steps {
                checkout scm
                sh 'rm -rf built-chart'
                unstash 'agristack-built-chart'
                withCredentials([usernamePassword(credentialsId: "${OAN_HELM_FORK_CRED_ID}", usernameVariable: 'GH_USER', passwordVariable: 'GH_TOKEN')]) {
                    sh '''
                      set -eu
                      docker build -t "oan-ci/chart-packaging:$IMAGE_TAG" ci/packaging
                      docker run --rm --user "$(id -u):$(id -g)" \
                        -v "$PWD:/repo" -w /repo \
                        -e HOME=/tmp -e GH_TOKEN \
                        "oan-ci/chart-packaging:$IMAGE_TAG" python ci/deploy/package_chart.py publish
                    '''
                }
            }
        }
        stage('Deploy') {
            when {
                beforeAgent true
                environment name: 'DEPLOYS', value: 'true'
            }
            agent { label 'oan-ci-deploy' }
            options { timeout(time: 25, unit: 'MINUTES') }
            steps {
                checkout scm
                sh 'rm -rf built-chart'
                unstash 'agristack-built-chart'
                withCredentials([file(credentialsId: 'agristack-kubeconfig', variable: 'KUBECONFIG')]) {
                    sh 'bash ci/deploy/deploy-agristack.sh farmer-registry agristack farmer.yaml'
                }
            }
        }
    }
    post {
        failure {
            script {
                try {
                    def author = ''
                    try { author = sh(script: "git log -1 --pretty=format:'%ae'", returnStdout: true).trim() } catch (ignored) { author = '' }
                    def recipients = ['simretyibeltal@gmail.com', 'pavanns.ns@gmail.com']
                    if (author && !author.contains('noreply')) { recipients = [author] + recipients }
                    mail(
                        to: recipients.unique().join(', '),
                        subject: "Build FAILED: ${env.JOB_NAME} #${env.BUILD_NUMBER}",
                        body: "Farmer Registry build or deploy failed.\n\nJob:     ${env.JOB_NAME}\nBranch:  ${env.BRANCH_NAME}\nBuild:   #${env.BUILD_NUMBER}\nURL:     ${env.BUILD_URL}\nConsole: ${env.BUILD_URL}console\n\nJenkins"
                    )
                } catch (err) {
                    echo "notification not sent: ${err.message}"
                }
            }
        }
        always {
            archiveArtifacts artifacts: 'service-outcomes/*.json,service-outcomes/*.tsv', allowEmptyArchive: true
            archiveArtifacts artifacts: 'ci-output/native-worker-save/**', allowEmptyArchive: true
        }
    }
}
}
return this
