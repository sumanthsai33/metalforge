# EKS managed add-ons. Each version is the default EKS recommends for this Kubernetes version,
# so a plan shows a change only when the Kubernetes version changes.

locals {
  # DaemonSets that every node needs before it can become Ready.
  addons_before_nodes = ["vpc-cni", "kube-proxy", "eks-pod-identity-agent"]
}

data "aws_eks_addon_version" "this" {
  for_each = toset(concat(local.addons_before_nodes, ["coredns"]))

  addon_name         = each.key
  kubernetes_version = aws_eks_cluster.main.version
  most_recent        = false
}

resource "aws_eks_addon" "before_nodes" {
  for_each = toset(local.addons_before_nodes)

  cluster_name                = aws_eks_cluster.main.name
  addon_name                  = each.key
  addon_version               = data.aws_eks_addon_version.this[each.key].version
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"

  # Turn on NetworkPolicy enforcement in the VPC CNI. Without it, NetworkPolicy objects are ignored.
  configuration_values = each.key == "vpc-cni" ? jsonencode({ enableNetworkPolicy = "true" }) : null
}

# CoreDNS is a Deployment: it needs nodes to run on, or the add-on never becomes healthy.
resource "aws_eks_addon" "coredns" {
  cluster_name                = aws_eks_cluster.main.name
  addon_name                  = "coredns"
  addon_version               = data.aws_eks_addon_version.this["coredns"].version
  resolve_conflicts_on_create = "OVERWRITE"
  resolve_conflicts_on_update = "OVERWRITE"

  depends_on = [aws_eks_node_group.main]
}
