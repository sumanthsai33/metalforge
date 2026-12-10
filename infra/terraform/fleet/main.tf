# What a server is made from (Phase 4), for the operator to launch (Phase 6): the launch template,
# the instance role and the internal load balancer. EC2 stands in for bare-metal machines.
#
# Subnets and the cluster security group come from the other layers' state.
data "terraform_remote_state" "network" {
  backend = "s3"
  config = {
    bucket  = var.state_bucket
    key     = "network/terraform.tfstate"
    region  = var.region
    profile = var.aws_profile
  }
}

data "terraform_remote_state" "eks" {
  backend = "s3"
  config = {
    bucket  = var.state_bucket
    key     = "eks/terraform.tfstate"
    region  = var.region
    profile = var.aws_profile
  }
}

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  network    = data.terraform_remote_state.network.outputs
  eks        = data.terraform_remote_state.eks.outputs

}
