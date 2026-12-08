# Database access for the inventory workloads, through EKS Pod Identity.
# One role per Kubernetes service account, each allowed exactly one thing:
#
#   service account          may                                      as
#   inventory-db-bootstrap   read the RDS master secret               (master user, once)
#   inventory-migrator       rds-db:connect                           inventory_migrator
#   inventory-api            rds-db:connect                           inventory_app

data "aws_caller_identity" "current" {}

locals {
  account_id  = data.aws_caller_identity.current.account_id
  cluster_arn = "arn:aws:eks:${var.region}:${local.account_id}:cluster/${local.eks.cluster_name}"

  # rds-db:connect is scoped to one database user on this one instance (its resource ID).
  dbuser_arn_prefix = "arn:aws:rds-db:${var.region}:${local.account_id}:dbuser:${aws_db_instance.main.resource_id}"

  workloads = {
    db-bootstrap = {
      service_account = "inventory-db-bootstrap"
      actions         = ["secretsmanager:GetSecretValue"]
      resources       = [aws_db_instance.main.master_user_secret[0].secret_arn]
    }
    migrator = {
      service_account = "inventory-migrator"
      actions         = ["rds-db:connect"]
      resources       = ["${local.dbuser_arn_prefix}/${var.migrator_db_user}"]
    }
    api = {
      service_account = "inventory-api"
      actions         = ["rds-db:connect"]
      resources       = ["${local.dbuser_arn_prefix}/${var.app_db_user}"]
    }
  }
}

# Only the EKS Pod Identity service may assume these roles, and only for this cluster
# in this account (confused-deputy protection).
data "aws_iam_policy_document" "pod_identity_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [local.cluster_arn]
    }
  }
}

resource "aws_iam_role" "workload" {
  for_each = local.workloads

  name               = "${var.project}-iam-${each.key}"
  description        = "Pod Identity role for ${var.k8s_namespace}/${each.value.service_account}"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_assume.json
}

data "aws_iam_policy_document" "workload" {
  for_each = local.workloads

  statement {
    actions   = each.value.actions
    resources = each.value.resources
  }
}

resource "aws_iam_role_policy" "workload" {
  for_each = local.workloads

  name   = "database-access"
  role   = aws_iam_role.workload[each.key].id
  policy = data.aws_iam_policy_document.workload[each.key].json
}

# Binds each role to its service account. The pod gets credentials from the Pod Identity
# agent on its node; nothing is stored in the pod or in Kubernetes Secrets.
resource "aws_eks_pod_identity_association" "workload" {
  for_each = local.workloads

  cluster_name    = local.eks.cluster_name
  namespace       = var.k8s_namespace
  service_account = each.value.service_account
  role_arn        = aws_iam_role.workload[each.key].arn
}
