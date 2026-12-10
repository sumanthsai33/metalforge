output "argocd_url" {
  description = "Address of the Argo CD web UI; sign in with IAM Identity Center."
  value       = aws_eks_capability.argocd.configuration[0].argo_cd[0].server_url
}
