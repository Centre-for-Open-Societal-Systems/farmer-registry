// Operator action dashboard-ui-promote-main, on staging (ci/pipelines/operator.groovy, approval by 'admin').
// Copies the dashboard UI image staging (UAT) runs to the immutable ECR tag eoan/farmer-registry/dashboard-ui:main-<commit>
// when oan_farmerregistry_dashboard main holds exactly the code that image was built from, and proposes ci/deploy/dashboard-ui-prod.json
// (archived as promotion/dashboard-ui-prod.json). Nothing is built and no cluster changes: the proposed pin reaches
// prod only through reviewed pull requests to main, then the operator actions prod-dry-run and prod-deploy.
def call() {
    node('oan-ci-deploy') {
        timestamps {
            timeout(time: 20, unit: 'MINUTES') {
                stage('Promote dashboard UI from main') {
                    checkout scm
                    dir('promotion') { deleteDir() }
                    withEnv(['AWS_REGION=ap-south-1', 'KUBECONFIG_CREDENTIAL=staging-farmer-kubeconfig']) {
                        withCredentials([
                            file(credentialsId: 'staging-farmer-kubeconfig', variable: 'KUBECONFIG'),
                            [$class: 'AmazonWebServicesCredentialsBinding', credentialsId: 'aws-ecr-creds']
                        ]) {
                            sh '''
                              set -eu
                              set +x
                              account=$(aws sts get-caller-identity --query Account --output text)
                              case "$account" in *[!0-9]*|'') exit 1 ;; esac
                              test "${#account}" = 12
                              export ECR_REGISTRY="$account.dkr.ecr.$AWS_REGION.amazonaws.com"
                              bash ci/dashboard/promote-ui-main.sh
                            '''
                        }
                    }
                    archiveArtifacts artifacts: 'promotion/dashboard-ui-prod.json', fingerprint: true
                    currentBuild.description = 'Dashboard UI promoted from main: commit promotion/dashboard-ui-prod.json as ci/deploy/dashboard-ui-prod.json'
                }
            }
        }
    }
}
return this
