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

output "asg_name" {
  description = "Auto Scaling group that keeps the servers running."
  value       = aws_autoscaling_group.nodes.name
}
