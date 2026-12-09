# The Auto Scaling group keeps `fleet_size` servers running, spread over the two AZs.
# A server that fails its EC2 status checks is replaced (the inventory record of a crashed
# instance stays behind until the operator, Phase 6, reconciles it).

resource "aws_autoscaling_group" "nodes" {
  name                = local.asg_name
  min_size            = var.fleet_size
  max_size            = var.fleet_size
  desired_capacity    = var.fleet_size
  vpc_zone_identifier = local.network.private_subnet_ids
  health_check_type   = "EC2"

  launch_template {
    id      = aws_launch_template.node.id
    version = aws_launch_template.node.latest_version
  }

  # When the group terminates a server it waits in Terminating:Wait until the agent has deleted
  # the inventory record and released the hook. If the agent never answers, AWS carries on after
  # the timeout: a stuck agent must not stop the fleet from shrinking or replacing machines.
  initial_lifecycle_hook {
    name                 = local.hook_name
    lifecycle_transition = "autoscaling:EC2_INSTANCE_TERMINATING"
    heartbeat_timeout    = var.termination_wait_seconds
    default_result       = "CONTINUE"
  }

  dynamic "tag" {
    for_each = merge(local.node_tags, { Name = "${var.project}-asg-nodes" })
    content {
      key                 = tag.key
      value               = tag.value
      propagate_at_launch = false
    }
  }
}
