# IAM for the AWS Load Balancer Controller, which creates ALBs from Kubernetes Ingress objects.
# The controller itself is installed with Helm (see README); Phase 5 moves it under Argo CD.

# Pod Identity: the EKS Pod Identity agent hands these credentials to one service account only.
data "aws_iam_policy_document" "pod_identity_assume" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lbc" {
  name               = "${var.project}-iam-eks-lbc"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_assume.json
}

# Upstream policy, copied unchanged from the controller's v3.7.1 release
# (docs/install/iam_policy.json). Update the file together with the Helm chart version.
resource "aws_iam_policy" "lbc" {
  #checkov:skip=CKV_AWS_355:Upstream policy; describe calls need Resource "*" because ARNs are unknown before creation.
  #checkov:skip=CKV_AWS_290:Upstream policy; write actions are limited by elbv2.k8s.aws/cluster tag conditions.
  name        = "${var.project}-iam-eks-lbc"
  description = "AWS Load Balancer Controller v3.7.1 (upstream policy)"
  policy      = file("${path.module}/policies/lbc-v3.7.1.json")
}

resource "aws_iam_role_policy_attachment" "lbc" {
  role       = aws_iam_role.lbc.name
  policy_arn = aws_iam_policy.lbc.arn
}

resource "aws_eks_pod_identity_association" "lbc" {
  cluster_name    = aws_eks_cluster.main.name
  namespace       = "kube-system"
  service_account = "aws-load-balancer-controller"
  role_arn        = aws_iam_role.lbc.arn

  # The agent must be running before a pod can use the association.
  depends_on = [aws_eks_addon.before_nodes]
}
