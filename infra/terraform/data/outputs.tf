output "endpoint" {
  description = "Host name of the PostgreSQL instance (resolves to a private IP only)."
  value       = aws_db_instance.main.address
}

output "port" {
  description = "PostgreSQL port."
  value       = aws_db_instance.main.port
}

output "database_name" {
  description = "Database created at launch."
  value       = aws_db_instance.main.db_name
}

output "master_secret_arn" {
  description = "Secrets Manager secret holding the generated admin password."
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "security_group_id" {
  description = "Security group of the database; later layers add rules here, never 0.0.0.0/0."
  value       = aws_security_group.rds.id
}

output "resource_id" {
  description = "Instance resource ID (db-...), the part of rds-db:connect ARNs that names this database."
  value       = aws_db_instance.main.resource_id
}

output "workload_role_arns" {
  description = "Pod Identity role per inventory workload (db-bootstrap, migrator, api)."
  value       = { for k, r in aws_iam_role.workload : k => r.arn }
}

output "api_reader_role_name" {
  description = "Role name of the read-only API caller, for METALFORGE_AUTH_ROLES."
  value       = aws_iam_role.api_reader.name
}

output "api_reader_role_arn" {
  description = "ARN of the read-only API caller, to assume when proving it cannot write."
  value       = aws_iam_role.api_reader.arn
}
