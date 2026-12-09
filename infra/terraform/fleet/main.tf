# The server fleet (Phase 4): an Auto Scaling group of small EC2 instances that register
# themselves in the inventory API. EC2 stands in for bare-metal machines.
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

  # Names are fixed strings so the instance role can be limited to this one group's ARN
  # without a dependency cycle (the group's launch template needs the role).
  asg_name  = "${var.project}-asg-nodes"
  hook_name = "${var.project}-hook-terminating"
  asg_arn   = "arn:aws:autoscaling:${var.region}:${local.account_id}:autoScalingGroup:*:autoScalingGroupName/${local.asg_name}"
}
