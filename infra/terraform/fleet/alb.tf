# An internal load balancer in front of the inventory API, for the servers (decision 012).
# The public ALB only accepts the developer's IP, and the servers' NAT address changes on every
# rebuild, so servers get their own door that exists only inside the VPC.
#
# Terraform owns the load balancer and target group, so the servers' launch template can hold its
# address. A TargetGroupBinding in the cluster (k8s/inventory-api/targetgroupbinding.yaml) lets the
# AWS Load Balancer Controller register the API pods in the target group.
#
# Billed per hour (about 0.025 USD) while it exists: destroy with the rest of the stack.

resource "aws_security_group" "alb" {
  name        = "${var.project}-sg-alb-internal"
  description = "Internal inventory API load balancer: HTTP from the servers only"
  vpc_id      = local.network.vpc_id

  tags = { Name = "${var.project}-sg-alb-internal" }
}

resource "aws_vpc_security_group_ingress_rule" "alb_from_nodes" {
  #checkov:skip=CKV_AWS_260:The source is the servers' security group, not 0.0.0.0/0; the check cannot read a referenced group.
  security_group_id            = aws_security_group.alb.id
  description                  = "HTTP from the servers"
  referenced_security_group_id = aws_security_group.node.id
  from_port                    = 80
  to_port                      = 80
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "alb_to_pods" {
  security_group_id            = aws_security_group.alb.id
  description                  = "API pods"
  referenced_security_group_id = local.eks.cluster_security_group_id
  from_port                    = var.api_port
  to_port                      = var.api_port
  ip_protocol                  = "tcp"
}

# The pods carry the cluster security group: let the load balancer reach them, and only it.
resource "aws_vpc_security_group_ingress_rule" "pods_from_alb" {
  security_group_id            = local.eks.cluster_security_group_id
  description                  = "Internal ALB to inventory API pods"
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = var.api_port
  to_port                      = var.api_port
  ip_protocol                  = "tcp"
}

resource "aws_lb" "internal" {
  #checkov:skip=CKV2_AWS_20:No HTTPS listener to redirect to, see the listener below and decisions.md (012).
  #checkov:skip=CKV_AWS_150:Deletion protection would block the end-of-session destroy; dev only.
  #checkov:skip=CKV_AWS_91:Access logs need a bucket (about 1 USD a month for nothing to read); the API logs every request with its caller.
  #checkov:skip=CKV2_AWS_28:A WAF costs 5 USD a month and the load balancer is reachable from inside the VPC only.
  name                       = "${var.project}-alb-internal"
  internal                   = true
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = local.network.public_subnet_ids
  drop_invalid_header_fields = true
}

resource "aws_lb_target_group" "api" {
  #checkov:skip=CKV_AWS_378:The API pods speak plain HTTP on the pod network, which the NetworkPolicy and security groups limit to this load balancer.
  name        = "${var.project}-tg-inventory-api"
  port        = var.api_port
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = local.network.vpc_id

  health_check {
    path    = "/health"
    matcher = "200"
  }
}

resource "aws_lb_listener" "http" {
  #checkov:skip=CKV_AWS_2:Plain HTTP inside the VPC for now. Every request carries a signature valid for 60 seconds for this API only, so a captured one cannot be replayed later. TLS comes with Client VPN (Phase 10). See decisions.md (012).
  #checkov:skip=CKV_AWS_103:No TLS listener, see above.
  load_balancer_arn = aws_lb.internal.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}
