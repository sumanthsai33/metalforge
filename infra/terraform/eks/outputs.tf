output "cluster_name" {
  description = "Name of the EKS cluster."
  value       = aws_eks_cluster.main.name
}

output "cluster_endpoint" {
  description = "HTTPS endpoint of the Kubernetes API."
  value       = aws_eks_cluster.main.endpoint
}

output "kubeconfig_command" {
  description = "Command that adds this cluster to ~/.kube/config."
  value       = "aws eks update-kubeconfig --name ${aws_eks_cluster.main.name} --region ${var.region} --profile ${var.aws_profile}"
}

output "node_role_arn" {
  description = "IAM role of the worker nodes."
  value       = aws_iam_role.node.arn
}

output "lbc_role_arn" {
  description = "IAM role the AWS Load Balancer Controller receives through Pod Identity."
  value       = aws_iam_role.lbc.arn
}

output "vpc_id" {
  description = "VPC the cluster runs in, needed by the Load Balancer Controller (IMDS is closed to pods)."
  value       = local.network.vpc_id
}

output "cluster_security_group_id" {
  description = "Security group EKS attaches to the control plane and managed nodes; the data layer allows it into RDS."
  value       = aws_eks_cluster.main.vpc_config[0].cluster_security_group_id
}
