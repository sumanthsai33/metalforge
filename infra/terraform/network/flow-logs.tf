data "aws_caller_identity" "current" {}

# Records every connection accepted or rejected in the VPC, so a blocked or
# unexpected connection can be investigated after the fact.
resource "aws_cloudwatch_log_group" "flow_logs" {
  #checkov:skip=CKV_AWS_158:Logs are encrypted by CloudWatch by default; a customer KMS key costs about 1 USD a month. See docs/decisions.md (005).
  #checkov:skip=CKV_AWS_338:A year of retention is a compliance default; a dev VPC with invented data keeps 7 days to limit cost.
  name              = "/${var.project}/vpc/flow-logs"
  retention_in_days = var.flow_log_retention_days
}

# The VPC Flow Logs service assumes this role to write into the log group.
data "aws_iam_policy_document" "flow_logs_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["vpc-flow-logs.amazonaws.com"]
    }

    # Only flow logs from this account may use the role (confused-deputy protection).
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [data.aws_caller_identity.current.account_id]
    }
  }
}

resource "aws_iam_role" "flow_logs" {
  name               = "${var.project}-iam-vpc-flow-logs"
  assume_role_policy = data.aws_iam_policy_document.flow_logs_assume.json
}

# Write access to this one log group only.
data "aws_iam_policy_document" "flow_logs_write" {
  statement {
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogStreams",
    ]
    resources = ["${aws_cloudwatch_log_group.flow_logs.arn}:*"]
  }
}

resource "aws_iam_role_policy" "flow_logs" {
  name   = "write-flow-logs"
  role   = aws_iam_role.flow_logs.id
  policy = data.aws_iam_policy_document.flow_logs_write.json
}

resource "aws_flow_log" "vpc" {
  vpc_id               = aws_vpc.main.id
  traffic_type         = "ALL"
  log_destination_type = "cloud-watch-logs"
  log_destination      = aws_cloudwatch_log_group.flow_logs.arn
  iam_role_arn         = aws_iam_role.flow_logs.arn

  # Aggregate every minute instead of the default 10, so investigations see traffic sooner.
  max_aggregation_interval = 60

  tags = { Name = "${var.project}-flowlog-vpc" }
}
