# ---------- Encryption key for Kubernetes Secrets ----------

# Envelope encryption: Secrets in etcd are encrypted with a data key that this KMS key protects.
resource "aws_kms_key" "eks" {
  description             = "Encrypts Kubernetes Secrets in ${local.cluster_name}"
  enable_key_rotation     = true
  deletion_window_in_days = 7

  # Account root can manage the key through IAM; EKS uses it through the cluster role's grants.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "AccountAdmin"
      Effect    = "Allow"
      Principal = { AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root" }
      Action    = "kms:*"
      Resource  = "*"
    }]
  })
}

resource "aws_kms_alias" "eks" {
  name          = "alias/${local.cluster_name}"
  target_key_id = aws_kms_key.eks.key_id
}

# ---------- Control-plane logs ----------

# Created before the cluster so Terraform, not EKS, owns its retention and deletes it on destroy.
resource "aws_cloudwatch_log_group" "eks" {
  #checkov:skip=CKV_AWS_158:CloudWatch encrypts logs by default; a second KMS key with a logs key policy is not worth it for dev. See docs/decisions.md (006).
  #checkov:skip=CKV_AWS_338:A year of retention is a compliance default; dev keeps 7 days to limit cost.
  name              = "/aws/eks/${local.cluster_name}/cluster"
  retention_in_days = var.log_retention_days
}

# ---------- Cluster IAM role ----------

data "aws_iam_policy_document" "cluster_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "cluster" {
  name               = "${var.project}-iam-eks-cluster"
  assume_role_policy = data.aws_iam_policy_document.cluster_assume.json
}

resource "aws_iam_role_policy_attachment" "cluster" {
  role       = aws_iam_role.cluster.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy"
}

# ---------- Cluster ----------

resource "aws_eks_cluster" "main" {
  #checkov:skip=CKV_AWS_39:The public endpoint is limited to public_access_cidrs (one /32); Phase 10 moves access behind Client VPN.
  #checkov:skip=CKV_AWS_339:Checkov 3.4.14's version list predates 1.37; AWS lists 1.37 in standard support until 2027-12-01 (aws eks describe-cluster-versions).
  name     = local.cluster_name
  version  = var.kubernetes_version
  role_arn = aws_iam_role.cluster.arn

  # Access is granted with EKS access entries (IAM API), not the aws-auth ConfigMap.
  # The creator gets no hidden admin rights: every admin is an explicit entry below.
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = false
  }

  # We install vpc-cni, kube-proxy and coredns ourselves as managed add-ons (addons.tf),
  # so their versions are visible and pinned in Terraform.
  bootstrap_self_managed_addons = false

  vpc_config {
    subnet_ids              = local.network.private_subnet_ids
    endpoint_private_access = true # nodes talk to the API inside the VPC
    endpoint_public_access  = true # kubectl from a laptop, but only from public_access_cidrs
    public_access_cidrs     = var.public_access_cidrs
  }

  encryption_config {
    resources = ["secrets"]
    provider {
      key_arn = aws_kms_key.eks.arn
    }
  }

  enabled_cluster_log_types = ["api", "audit", "authenticator", "controllerManager", "scheduler"]

  depends_on = [
    aws_iam_role_policy_attachment.cluster,
    aws_cloudwatch_log_group.eks,
  ]
}

# ---------- Admin access ----------

resource "aws_eks_access_entry" "admin" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = data.aws_iam_session_context.current.issuer_arn
}

resource "aws_eks_access_policy_association" "admin" {
  cluster_name  = aws_eks_cluster.main.name
  principal_arn = aws_eks_access_entry.admin.principal_arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"

  access_scope {
    type = "cluster"
  }
}
