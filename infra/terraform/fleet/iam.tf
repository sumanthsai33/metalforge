# The role every server runs as. The API recognises it by name ("<account>/metalforge-iam-node")
# and gives it the `self` scope: a server may touch only its own record (decision 011).
# The agent needs no AWS permissions: it only signs its identity.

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
  description        = "Server instances: sign API requests"
  assume_role_policy = data.aws_iam_policy_document.node_assume.json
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
