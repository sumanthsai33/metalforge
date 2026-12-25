# The identity of the AI agent (Phase 9). It can look and never touch: three separate barriers.
#   1. AWS: only describe calls, below.
#   2. Inventory API: the role is mapped to the `read` scope in config.tf, so writes get a 403.
#   3. Kubernetes: the built-in read-only "view" policy, plus two narrow extra rules below.
# The agent's own code adds a fourth (kubectl is limited to get and logs), but nothing relies on it.
#
# Only your own SSO administrator role may assume it, the same as the API reader (decision 010).

data "aws_iam_policy_document" "agent_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.account_id}:root"]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:PrincipalArn"
      values   = ["arn:aws:iam::${local.account_id}:role/aws-reserved/sso.amazonaws.com/*AWSReservedSSO_AdministratorAccess_*"]
    }
  }
}

resource "aws_iam_role" "agent" {
  name                 = "${var.project}-iam-agent"
  description          = "The AI SRE agent: describe calls and read-only cluster access, nothing that changes"
  assume_role_policy   = data.aws_iam_policy_document.agent_assume.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "agent" {
  # checkov:skip=CKV_AWS_356: describe calls cannot be limited to particular resources, and they only read
  # checkov:skip=CKV_AWS_111: no write access is granted, only Describe actions
  statement {
    sid = "DescribeOnly"
    actions = [
      "ec2:DescribeInstances",
      "ec2:DescribeInstanceStatus",
      "rds:DescribeDBInstances",
      "rds:DescribeEvents",
      "eks:DescribeCluster",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "agent" {
  name   = "${var.project}-iam-agent-describe"
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent.json
}

# Calling the model: one inference profile and the one model behind it. A cross-region profile
# needs both ARNs, and the condition stops the model ARN being used outside that profile.
data "aws_iam_policy_document" "agent_model" {
  statement {
    sid       = "InvokeTheProfile"
    actions   = ["bedrock:InvokeModel"]
    resources = ["arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/${var.agent_inference_profile}"]
  }

  statement {
    sid       = "InvokeTheModelBehindIt"
    actions   = ["bedrock:InvokeModel"]
    resources = ["arn:aws:bedrock:*::foundation-model/${var.agent_model}"]

    condition {
      test     = "StringLike"
      variable = "bedrock:InferenceProfileArn"
      values   = ["arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/${var.agent_inference_profile}"]
    }
  }
}

resource "aws_iam_role_policy" "agent_model" {
  name   = "${var.project}-iam-agent-model"
  role   = aws_iam_role.agent.id
  policy = data.aws_iam_policy_document.agent_model.json
}

# Kubernetes access. AmazonEKSViewPolicy lets it read most objects, but not secrets and not the
# service proxy, so the two extra rules below are what let it ask Prometheus and Alertmanager.
resource "aws_eks_access_entry" "agent" {
  cluster_name      = local.eks.cluster_name
  principal_arn     = aws_iam_role.agent.arn
  type              = "STANDARD"
  kubernetes_groups = ["${var.project}-agent"]
}

resource "aws_eks_access_policy_association" "agent_view" {
  cluster_name  = local.eks.cluster_name
  principal_arn = aws_iam_role.agent.arn
  policy_arn    = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSViewPolicy"

  access_scope {
    type = "cluster"
  }

  depends_on = [aws_eks_access_entry.agent]
}

# Ask Prometheus and Alertmanager (GET only, those two services only).
resource "kubernetes_role_v1" "agent_monitoring" {
  metadata {
    name      = "${var.project}-agent-monitoring"
    namespace = "monitoring"
  }

  rule {
    api_groups     = [""]
    resources      = ["services/proxy"]
    resource_names = ["monitoring-prometheus:9090", "monitoring-alertmanager:9093"]
    verbs          = ["get"]
  }
}

resource "kubernetes_role_binding_v1" "agent_monitoring" {
  metadata {
    name      = "${var.project}-agent-monitoring"
    namespace = "monitoring"
  }

  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "Role"
    name      = kubernetes_role_v1.agent_monitoring.metadata[0].name
  }

  subject {
    api_group = "rbac.authorization.k8s.io"
    kind      = "Group"
    name      = "${var.project}-agent"
  }
}

# Read the Server resources and the nodes: the view policy covers neither custom resources nor
# cluster-scoped objects, which the live stack showed as "nodes is forbidden".
resource "kubernetes_cluster_role_v1" "agent_servers" {
  metadata {
    name = "${var.project}-agent-servers"
  }

  rule {
    api_groups = ["metalforge.dev"]
    resources  = ["servers"]
    verbs      = ["get", "list", "watch"]
  }

  rule {
    api_groups = [""]
    resources  = ["nodes"]
    verbs      = ["get", "list", "watch"]
  }
}

resource "kubernetes_cluster_role_binding_v1" "agent_servers" {
  metadata {
    name = "${var.project}-agent-servers"
  }

  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "ClusterRole"
    name      = kubernetes_cluster_role_v1.agent_servers.metadata[0].name
  }

  subject {
    api_group = "rbac.authorization.k8s.io"
    kind      = "Group"
    name      = "${var.project}-agent"
  }
}
