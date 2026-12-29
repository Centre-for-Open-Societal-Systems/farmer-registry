// One multibranch job; pull requests always use validation-only dev behavior.
def delivery
node {
    checkout scm
    def environment = env.BRANCH_NAME == 'staging' && !env.CHANGE_ID ? 'staging' :
        env.BRANCH_NAME == 'main' && !env.CHANGE_ID ? 'main' :
        env.BRANCH_NAME == 'develop_agristack' && !env.CHANGE_ID ? 'agristack' : 'dev'
    delivery = load("ci/pipelines/${environment}.groovy")
}
delivery.call()
