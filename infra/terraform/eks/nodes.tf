# ---------- Node IAM role ----------

data "aws_iam_policy_document" "node_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "node" {
  name               = "${var.project}-iam-eks-node"
  assume_role_policy = data.aws_iam_policy_document.node_assume.json
}

# Join the cluster, let the VPC CNI assign pod IPs, and pull images from ECR (read-only).
resource "aws_iam_role_policy_attachment" "node" {
  for_each = toset([
    "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
    "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPullOnly",
  ])

  role       = aws_iam_role.node.name
  policy_arn = each.value
}

# ---------- Launch template ----------

resource "aws_launch_template" "node" {
  name_prefix = "${var.project}-lt-eks-node-"

  # IMDSv2 only, with a hop limit of 1: a pod is one network hop away from the node,
  # so it cannot read the node role's credentials. Pods get AWS access through Pod Identity.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/xvda"

    ebs {
      volume_size           = var.node_disk_gb
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  tag_specifications {
    resource_type = "instance"
    tags          = { Name = "${var.project}-ec2-eks-node" }
  }

  tag_specifications {
    resource_type = "volume"
    tags          = { Name = "${var.project}-ebs-eks-node" }
  }
}

# ---------- Managed node group ----------

resource "aws_eks_node_group" "main" {
  cluster_name    = aws_eks_cluster.main.name
  node_group_name = "${var.project}-ng-default"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = local.network.private_subnet_ids

  ami_type       = "AL2023_x86_64_STANDARD"
  capacity_type  = var.node_capacity_type
  instance_types = var.node_instance_types

  launch_template {
    id      = aws_launch_template.node.id
    version = aws_launch_template.node.latest_version
  }

  scaling_config {
    desired_size = var.node_desired_size
    min_size     = var.node_min_size
    max_size     = var.node_max_size
  }

  # Replace one node at a time during upgrades, so the cluster keeps running.
  update_config {
    max_unavailable = 1
  }

  labels = {
    "metalforge.io/capacity" = lower(var.node_capacity_type)
  }

  # Nodes need the CNI and kube-proxy before they can become Ready.
  depends_on = [
    aws_iam_role_policy_attachment.node,
    aws_eks_addon.before_nodes,
  ]

  # A cluster autoscaler (later) changes desired_size; Terraform must not fight it.
  lifecycle {
    ignore_changes = [scaling_config[0].desired_size]
  }
}
