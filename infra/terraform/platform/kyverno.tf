# Kyverno must read the image and its signature from ECR before admitting a pod.

data "aws_iam_policy_document" "pod_identity_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "kyverno" {
  name               = "${var.project}-iam-eks-kyverno"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_assume.json
}

data "aws_iam_policy_document" "kyverno_ecr" {
  statement {
    sid       = "GetLoginToken"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # this action does not support resource-level scoping
  }

  statement {
    sid       = "ReadImagesAndSignatures"
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    resources = ["arn:aws:ecr:${var.region}:${local.account_id}:repository/${var.project}-ecr-api"]
  }
}

resource "aws_iam_role_policy" "kyverno_ecr" {
  name   = "${var.project}-iam-eks-kyverno-ecr"
  role   = aws_iam_role.kyverno.id
  policy = data.aws_iam_policy_document.kyverno_ecr.json
}

# The admission controller checks new pods; the reports controller re-checks running ones.
resource "aws_eks_pod_identity_association" "kyverno" {
  for_each        = toset(["kyverno-admission-controller", "kyverno-reports-controller"])
  cluster_name    = local.eks.cluster_name
  namespace       = "kyverno"
  service_account = each.key
  role_arn        = aws_iam_role.kyverno.arn
}
