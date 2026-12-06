output "state_bucket_name" {
  description = "Name of the S3 bucket that holds Terraform state for every other layer."
  value       = aws_s3_bucket.state.id
}

output "state_bucket_arn" {
  description = "ARN of the state bucket, for IAM policies that need to read or write state."
  value       = aws_s3_bucket.state.arn
}
