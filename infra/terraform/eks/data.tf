data "aws_caller_identity" "current" {}

# The SSO role behind the current session (not the temporary session ARN),
# so the person who applies this layer gets cluster-admin through an access entry.
data "aws_iam_session_context" "current" {
  arn = data.aws_caller_identity.current.arn
}

# VPC and subnet IDs come from the network layer's state, so nothing is hardcoded here.
data "terraform_remote_state" "network" {
  backend = "s3"

  config = {
    bucket  = var.state_bucket
    key     = "network/terraform.tfstate"
    region  = var.region
    profile = var.aws_profile
  }
}

locals {
  cluster_name = "${var.project}-eks-main"
  network      = data.terraform_remote_state.network.outputs
}
