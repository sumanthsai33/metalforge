# Subnet IDs and the cluster security group come from the other layers' state.
data "terraform_remote_state" "network" {
  backend = "s3"
  config = {
    bucket  = var.state_bucket
    key     = "network/terraform.tfstate"
    region  = var.region
    profile = var.aws_profile
  }
}

data "terraform_remote_state" "eks" {
  backend = "s3"
  config = {
    bucket  = var.state_bucket
    key     = "eks/terraform.tfstate"
    region  = var.region
    profile = var.aws_profile
  }
}

locals {
  name    = "${var.project}-rds-inventory"
  network = data.terraform_remote_state.network.outputs
  eks     = data.terraform_remote_state.eks.outputs
}

# ---------- Where the database lives ----------

# The database subnets have no route to the internet (network layer, decision 005).
resource "aws_db_subnet_group" "main" {
  name       = local.name
  subnet_ids = local.network.database_subnet_ids
}

# Only the EKS cluster security group (nodes and their pods) may connect, and only on 5432.
resource "aws_security_group" "rds" {
  name        = local.name
  description = "PostgreSQL, reachable from the EKS cluster only"
  vpc_id      = local.network.vpc_id

  tags = { Name = local.name }
}

resource "aws_vpc_security_group_ingress_rule" "from_eks" {
  security_group_id            = aws_security_group.rds.id
  description                  = "PostgreSQL from EKS nodes and pods"
  referenced_security_group_id = local.eks.cluster_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

# No egress rule: the database never starts a connection.

# ---------- Settings ----------

resource "aws_db_parameter_group" "main" {
  name   = local.name
  family = "postgres${split(".", var.postgres_version)[0]}"

  # Refuse any connection that is not TLS. A static parameter: AWS records it as
  # pending-reboot; it is active from creation because the group is attached at launch.
  parameter {
    name         = "rds.force_ssl"
    value        = "1"
    apply_method = "pending-reboot"
  }

  # Log statements that take longer than one second, to find slow queries.
  parameter {
    name  = "log_min_duration_statement"
    value = "1000"
  }
}

# Created before the instance so Terraform owns its retention and deletes it on destroy.
resource "aws_cloudwatch_log_group" "postgres" {
  #checkov:skip=CKV_AWS_158:CloudWatch encrypts logs by default; a customer KMS key is not worth it for dev. See docs/decisions.md (007).
  #checkov:skip=CKV_AWS_338:A year of retention is a compliance default; dev keeps 7 days to limit cost.
  name              = "/aws/rds/instance/${local.name}/postgresql"
  retention_in_days = var.log_retention_days
}

# ---------- The instance ----------

resource "aws_db_instance" "main" {
  #checkov:skip=CKV_AWS_157:Single-AZ by the dev convention; Multi-AZ doubles the cost. See docs/decisions.md (007).
  #checkov:skip=CKV_AWS_293:No deletion protection in dev, because the instance is destroyed every session.
  #checkov:skip=CKV_AWS_118:Enhanced monitoring adds a role and per-second metrics cost; CloudWatch basic metrics are enough for dev.
  #checkov:skip=CKV2_AWS_60:Snapshots are skipped on destroy in dev; tags are copied for when they are enabled.
  #checkov:skip=CKV_AWS_354:Performance Insights uses the AWS-managed RDS key; a customer KMS key costs about 1 USD a month for dev data.
  identifier     = local.name
  engine         = "postgres"
  engine_version = var.postgres_version
  instance_class = var.instance_class

  db_name  = var.database_name
  username = var.master_username

  # RDS generates the password and stores it in Secrets Manager; it never appears in Terraform state.
  manage_master_user_password = true

  # IAM authentication: later, pods can log in with a short-lived token instead of a password.
  iam_database_authentication_enabled = true

  allocated_storage = var.storage_gb
  storage_type      = "gp3"
  storage_encrypted = true

  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.rds.id]
  publicly_accessible    = false
  multi_az               = false

  parameter_group_name            = aws_db_parameter_group.main.name
  enabled_cloudwatch_logs_exports = ["postgresql", "upgrade"]

  auto_minor_version_upgrade = true
  backup_retention_period    = var.backup_retention_days
  copy_tags_to_snapshot      = true

  # Performance Insights' free tier (7 days) shows which queries load the database.
  performance_insights_enabled          = true
  performance_insights_retention_period = 7

  # Dev: the instance is destroyed every session, so no final snapshot and no deletion protection.
  skip_final_snapshot = true
  deletion_protection = false

  depends_on = [aws_cloudwatch_log_group.postgres]
}
