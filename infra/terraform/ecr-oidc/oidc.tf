# Tells AWS to trust identity tokens issued by GitHub Actions. One per account.
# No thumbprint: AWS validates GitHub's certificate against its own trusted CAs.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# Who may assume the role: only a run of this repo, on this branch, with AWS as the audience.
data "aws_iam_policy_document" "github_assume" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      # GitHub's sub claim embeds the permanent numeric IDs: repo:<owner>@<id>/<repo>@<id>:ref:...
      # The IDs survive renames, so a recreated repo with the same name cannot assume this role.
      values = ["repo:${var.github_owner}@${var.github_owner_id}/${var.github_repo}@${var.github_repo_id}:ref:refs/heads/${var.github_branch}"]
    }
  }
}

resource "aws_iam_role" "github_ecr_push" {
  name               = "${var.project}-iam-github-ecr-push"
  description        = "Assumed by GitHub Actions via OIDC to push images to the ${var.project} ECR repository."
  assume_role_policy = data.aws_iam_policy_document.github_assume.json

  # Credentials from this role expire after one hour.
  max_session_duration = 3600
}

# What the role may do: log in to ECR, and push to one repository. Nothing else.
data "aws_iam_policy_document" "ecr_push" {
  statement {
    sid       = "GetLoginToken"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # this action does not support resource-level scoping
  }

  statement {
    sid = "PushToApiRepository"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",          # read manifests and list the signatures attached to an image
      "ecr:GetDownloadUrlForLayer", # download a signature to verify it
      "ecr:InitiateLayerUpload",
      "ecr:UploadLayerPart",
      "ecr:CompleteLayerUpload",
      "ecr:PutImage",
    ]
    resources = [aws_ecr_repository.api.arn]
  }
}

resource "aws_iam_role_policy" "ecr_push" {
  name   = "ecr-push-api"
  role   = aws_iam_role.github_ecr_push.id
  policy = data.aws_iam_policy_document.ecr_push.json
}
