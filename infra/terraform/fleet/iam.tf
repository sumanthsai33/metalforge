# The role every server runs as. The API recognises it by name ("<account>/metalforge-iam-node")
# and gives it the `self` scope: a server may touch only its own record (decision 011).
# Its AWS permissions are as small as the agent's needs: release its own termination.

data "aws_iam_policy_document" "node_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "node" {
  name               = "${var.project}-iam-node"
  description        = "Server instances: sign API requests, release own lifecycle hook"
  assume_role_policy = data.aws_iam_policy_document.node_assume.json
}

data "aws_iam_policy_document" "node" {
  statement {
    sid       = "ReleaseOwnTermination"
    actions   = ["autoscaling:CompleteLifecycleAction"]
    resources = [local.asg_arn]
  }
}

resource "aws_iam_role_policy" "node" {
  name   = "${var.project}-iam-node-lifecycle"
  role   = aws_iam_role.node.id
  policy = data.aws_iam_policy_document.node.json
}

# Shell access without SSH: no key pair, no inbound port. Session Manager reaches out from the
# instance over HTTPS, and every session is logged by AWS.
resource "aws_iam_role_policy_attachment" "node_ssm" {
  role       = aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_instance_profile" "node" {
  name = "${var.project}-iam-node"
  role = aws_iam_role.node.name
}
