# What the cluster needs before Argo CD can take over (Phase 5): the values only Terraform knows,
# Argo CD itself, and the identity Kyverno uses to read signatures.
data "terraform_remote_state" "layer" {
  for_each = toset(["eks", "data", "fleet"])
  backend  = "s3"
  config = {
    bucket  = var.state_bucket
    key     = "${each.key}/terraform.tfstate"
    region  = var.region
    profile = var.aws_profile
  }
}

data "aws_caller_identity" "current" {}

data "aws_eks_cluster" "main" {
  name = local.eks.cluster_name
}

# The SSO administrator role; its name ends in a random suffix, so it is looked up, not typed.
data "aws_iam_roles" "sso_admin" {
  name_regex  = "^AWSReservedSSO_AdministratorAccess_"
  path_prefix = "/aws-reserved/sso.amazonaws.com/"
}

locals {
  account_id = data.aws_caller_identity.current.account_id
  eks        = data.terraform_remote_state.layer["eks"].outputs
  db         = data.terraform_remote_state.layer["data"].outputs
  fleet      = data.terraform_remote_state.layer["fleet"].outputs
}
