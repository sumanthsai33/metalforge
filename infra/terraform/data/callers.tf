# A read-only caller of the inventory API (decision 010). It needs no AWS permissions at all:
# the API only asks STS "who is this?", which any role may do. What matters is the role's name,
# which the API's role table maps to the `read` scope. The Phase 9 agent gets a role like this,
# so "the agent cannot change a server" is enforced by the API, not by the agent's prompt.
#
# Only your own SSO administrator role may assume it, to prove the API refuses writes.

data "aws_iam_policy_document" "api_reader_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.account_id}:root"]
    }

    # The account root principal alone would let any role in the account with sts:AssumeRole
    # try. This condition narrows it to SSO administrator sessions (the path has no region
    # segment when Identity Center is in us-east-1, hence the leading wildcard).
    condition {
      test     = "ArnLike"
      variable = "aws:PrincipalArn"
      values   = ["arn:aws:iam::${local.account_id}:role/aws-reserved/sso.amazonaws.com/*AWSReservedSSO_AdministratorAccess_*"]
    }
  }
}

resource "aws_iam_role" "api_reader" {
  name                 = "${var.project}-iam-api-reader"
  description          = "Read-only caller of the inventory API; holds no AWS permissions"
  assume_role_policy   = data.aws_iam_policy_document.api_reader_assume.json
  max_session_duration = 3600
}
