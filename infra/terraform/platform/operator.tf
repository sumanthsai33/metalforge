# What the server operator (app/controller) may do in AWS: describe instances, launch from one
# template, and terminate only what it launched. It also gets its settings and its namespace.

locals {
  ec2_arn  = "arn:aws:ec2:${var.region}:${local.account_id}"
  template = local.fleet.launch_template_arn
}

data "aws_iam_policy_document" "operator" {
  statement {
    sid       = "Look" # describe calls cannot be limited to particular resources
    actions   = ["ec2:DescribeInstances", "ec2:DescribeInstanceStatus"]
    resources = ["*"]
  }

  # A launch is allowed only from the fleet's template, only in the two small sizes, and only if
  # the instance is tagged as this project's.
  statement {
    sid       = "LaunchTaggedInstance"
    actions   = ["ec2:RunInstances"]
    resources = ["${local.ec2_arn}:instance/*"]

    condition {
      test     = "ArnEquals"
      variable = "ec2:LaunchTemplate"
      values   = [local.template]
    }
    condition {
      test     = "StringEquals"
      variable = "ec2:InstanceType"
      values   = ["t3.micro", "t3.small"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/Project"
      values   = [var.project]
    }
    condition {
      test     = "Null"
      variable = "aws:RequestTag/metalforge-server-uid"
      values   = ["false"]
    }
  }

  statement {
    sid     = "LaunchPartsFromTemplate"
    actions = ["ec2:RunInstances"]
    resources = [
      "arn:aws:ec2:${var.region}::image/*",
      "${local.ec2_arn}:network-interface/*",
      "${local.ec2_arn}:security-group/*",
      "${local.ec2_arn}:subnet/*",
      "${local.ec2_arn}:volume/*",
      local.template,
    ]

    condition {
      test     = "ArnEquals"
      variable = "ec2:LaunchTemplate"
      values   = [local.template]
    }
  }

  statement {
    sid       = "TagOnlyWhileLaunching"
    actions   = ["ec2:CreateTags"]
    resources = ["${local.ec2_arn}:*/*"]

    condition {
      test     = "StringEquals"
      variable = "ec2:CreateAction"
      values   = ["RunInstances"]
    }
  }

  # EKS nodes carry the Project tag too, so the Server tag is what decides.
  statement {
    sid       = "TerminateOnlyOwnServers"
    actions   = ["ec2:TerminateInstances"]
    resources = ["${local.ec2_arn}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/Project"
      values   = [var.project]
    }
    condition {
      test     = "Null"
      variable = "aws:ResourceTag/metalforge-server-uid"
      values   = ["false"]
    }
  }

  statement {
    sid       = "ReadTheAmiTheTemplateNames" # resolve:ssm: in the launch template
    actions   = ["ssm:GetParameters"]
    resources = ["arn:aws:ssm:${var.region}::parameter/aws/service/ami-amazon-linux-latest/*"]
  }

  statement {
    sid       = "GiveServersTheirRoleOnly"
    actions   = ["iam:PassRole"]
    resources = [local.fleet.node_role_arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "operator" {
  name               = "${var.project}-iam-eks-operator"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_assume.json
}

resource "aws_iam_role_policy" "operator" {
  name   = "${var.project}-iam-eks-operator-ec2"
  role   = aws_iam_role.operator.id
  policy = data.aws_iam_policy_document.operator.json
}

resource "aws_eks_pod_identity_association" "operator" {
  cluster_name    = local.eks.cluster_name
  namespace       = "fleet"
  service_account = "server-operator"
  role_arn        = aws_iam_role.operator.arn
}

resource "kubernetes_namespace_v1" "fleet" {
  metadata {
    name = "fleet"
    labels = {
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_config_map_v1" "operator" {
  metadata {
    name      = "server-operator"
    namespace = kubernetes_namespace_v1.fleet.metadata[0].name
  }

  data = {
    METALFORGE_AWS_REGION      = var.region
    METALFORGE_API_URL         = "http://inventory-api.inventory.svc.cluster.local" # inside the cluster
    METALFORGE_LAUNCH_TEMPLATE = local.fleet.launch_template_name
    METALFORGE_SUBNET_IDS      = jsonencode(local.fleet.subnet_ids)
  }
}
