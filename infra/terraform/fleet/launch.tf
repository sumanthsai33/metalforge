# What a server is: a launch template and the cloud-init that turns a blank machine into a
# registered inventory entry. The same files run in the proof and on every replacement.

resource "aws_security_group" "node" {
  name        = "${var.project}-sg-node"
  description = "Servers: no inbound traffic at all; outbound HTTPS and the internal ALB"
  vpc_id      = local.network.vpc_id

  tags = { Name = "${var.project}-sg-node" }
}

resource "aws_vpc_security_group_egress_rule" "node_to_alb" {
  security_group_id            = aws_security_group.node.id
  description                  = "Inventory API through the internal ALB"
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = 80
  to_port                      = 80
  ip_protocol                  = "tcp"
}

# Package repositories and the Session Manager API. One NAT gateway serves them.
resource "aws_vpc_security_group_egress_rule" "node_https" {
  security_group_id = aws_security_group.node.id
  description       = "HTTPS: package repositories, AWS APIs"
  cidr_ipv4         = "0.0.0.0/0"
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

locals {
  # The agent and the modules it imports are shipped from the repo, so there is one copy of
  # the request signing and the log format. Each is gzipped and base64 encoded: EC2 allows 16 KB of user data.
  agent_files = {
    "/opt/metalforge/node_agent.py"   = "${path.module}/../../../cloud-init/node_agent.py"
    "/opt/metalforge/app/__init__.py" = "${path.module}/../../../app/__init__.py"
    "/opt/metalforge/app/auth.py"     = "${path.module}/../../../app/auth.py"
    "/opt/metalforge/app/signing.py"  = "${path.module}/../../../app/signing.py"
    "/opt/metalforge/app/logs.py"     = "${path.module}/../../../app/logs.py"
  }

  user_data = templatefile("${path.module}/../../../cloud-init/node.yaml.tftpl", {
    files            = { for path, source in local.agent_files : path => base64gzip(file(source)) }
    ansible_repo_url = var.ansible_repo_url
    ansible_ref      = var.ansible_ref
    boto3_version    = regex("(?m)^boto3==([0-9.]+)", file("${path.module}/../../../requirements.txt"))[0]
    settings = {
      REGION   = var.region
      AUDIENCE = var.api_audience
      API_URL  = "http://${aws_lb.internal.dns_name}"
    }
  })

  node_tags = {
    Project   = var.project
    Env       = var.env
    ManagedBy = "terraform"
  }
}

resource "aws_launch_template" "node" {
  name          = "${var.project}-lt-node"
  description   = "Server: Amazon Linux 2023, cloud-init registers it with the inventory API"
  image_id      = "resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
  instance_type = var.instance_type
  user_data     = base64encode(local.user_data)
  ebs_optimized = true

  iam_instance_profile {
    arn = aws_iam_instance_profile.node.arn
  }

  # Not a network_interfaces block: the operator chooses the subnet at launch, and the two would
  # conflict. The private subnets give no public IP.
  vpc_security_group_ids = [aws_security_group.node.id]

  # IMDSv2 only, one hop: a process in a container cannot reach the instance credentials, and
  # a server-side request forgery cannot read them with a plain GET.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/xvda"

    ebs {
      volume_size           = 8
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  # Detailed monitoring is 0.14 USD per instance per month for 1-minute metrics nobody reads here.
  monitoring {
    enabled = false
  }

  tag_specifications {
    resource_type = "instance"
    tags          = local.node_tags
  }

  tag_specifications {
    resource_type = "volume"
    tags          = merge(local.node_tags, { Name = "${var.project}-ebs-node" })
  }
}
