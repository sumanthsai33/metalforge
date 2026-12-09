# STS interface endpoint (decision 010). The API verifies every caller by sending its signed
# GetCallerIdentity request to STS. With this endpoint, sts.<region>.amazonaws.com resolves to
# private addresses inside the VPC, so that traffic never uses the NAT gateway or the internet and
# the API pods' NetworkPolicy can allow 443 to these two subnets only, not to the whole internet.
#
# The endpoint's network interfaces sit in the database subnets: they already have no route out,
# and the API pods are already allowed to reach them (for PostgreSQL). Billed per hour per AZ
# (about 0.013 USD each): destroy with the rest of the stack after use.

resource "aws_security_group" "vpce_sts" {
  name        = "${var.project}-sg-vpce-sts"
  description = "HTTPS to the STS interface endpoint, from inside the VPC only"
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${var.project}-sg-vpce-sts" }
}

resource "aws_vpc_security_group_ingress_rule" "vpce_sts_https" {
  security_group_id = aws_security_group.vpce_sts.id
  description       = "HTTPS from the VPC"
  cidr_ipv4         = aws_vpc.main.cidr_block
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
}

resource "aws_vpc_endpoint" "sts" {
  vpc_id              = aws_vpc.main.id
  service_name        = "com.amazonaws.${var.region}.sts"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = aws_subnet.database[*].id
  security_group_ids  = [aws_security_group.vpce_sts.id]
  private_dns_enabled = true

  tags = { Name = "${var.project}-vpce-sts" }
}
