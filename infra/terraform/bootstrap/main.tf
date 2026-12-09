data "aws_caller_identity" "current" {}

locals {
  # The account ID makes the name globally unique without hardcoding it.
  state_bucket_name = "${var.project}-s3-tfstate-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket" "state" {
  #checkov:skip=CKV_AWS_145:SSE-S3 (AES256) is enough for dev state; a customer KMS key costs about 1 USD a month. See docs/decisions.md (002) and 004.
  #checkov:skip=CKV_AWS_18:Access logging needs a second log bucket that would raise the same finding; CloudTrail already records API calls.
  #checkov:skip=CKV_AWS_144:Cross-region replication doubles storage and needs a second region; versioning already allows recovery of a bad state.
  #checkov:skip=CKV2_AWS_62:No consumer for bucket events exists; revisit if state changes should trigger automation.
  bucket = local.state_bucket_name

  # Losing this bucket loses the record of everything Terraform manages.
  lifecycle {
    prevent_destroy = true
  }
}

# Versioning lets us recover an earlier state file after a bad apply.
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket = aws_s3_bucket.state.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Old versions are kept for recovery, then expire so storage does not grow forever.
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  # Versioning must be on before a rule can refer to noncurrent versions.
  depends_on = [aws_s3_bucket_versioning.state]

  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = var.noncurrent_version_expiry_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

# Refuse any request that is not sent over TLS.
data "aws_iam_policy_document" "state_tls_only" {
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = data.aws_iam_policy_document.state_tls_only.json

  # The public access block and the policy are both bucket-level writes; apply them in turn.
  depends_on = [aws_s3_bucket_public_access_block.state]
}
