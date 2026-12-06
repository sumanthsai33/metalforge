output "ecr_repository_url" {
  description = "Registry URL the CI workflow tags and pushes the image to."
  value       = aws_ecr_repository.api.repository_url
}

output "github_ecr_push_role_arn" {
  description = "Role ARN the GitHub Actions workflow assumes via OIDC."
  value       = aws_iam_role.github_ecr_push.arn
}
