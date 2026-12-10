output "api_url" {
  description = "Address of the internal load balancer; the servers register through it."
  value       = "http://${aws_lb.internal.dns_name}"
}

output "target_group_arn" {
  description = "Target group the TargetGroupBinding in the cluster fills with the API pods."
  value       = aws_lb_target_group.api.arn
}

output "node_role_name" {
  description = "Role name of the servers; add it to the API's role table with scope self."
  value       = aws_iam_role.node.name
}

output "launch_template_name" {
  description = "Launch template the operator starts servers from."
  value       = aws_launch_template.node.name
}

output "launch_template_arn" {
  description = "Limits the operator's permission to launching from this template only."
  value       = aws_launch_template.node.arn
}

output "node_role_arn" {
  description = "The only role the operator may hand to an instance."
  value       = aws_iam_role.node.arn
}

output "subnet_ids" {
  description = "Private subnets the operator spreads servers over."
  value       = local.network.private_subnet_ids
}
