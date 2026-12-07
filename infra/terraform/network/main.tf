locals {
  # "ap-south-1a" -> "1a", used in resource names.
  az_suffix = [for az in var.azs : substr(az, length(az) - 2, 2)]

  # Subnet ranges carved out of the /16, one per AZ in each tier:
  #   private  /20 (4,096 IPs): EKS nodes and pods; the VPC CNI gives every pod a VPC IP.
  #   public   /24 (256 IPs):   ALB and NAT gateway only.
  #   database /24 (256 IPs):   RDS only, no route to the internet.
  private_cidrs  = [for i, _ in var.azs : cidrsubnet(var.vpc_cidr, 4, i)]       # 10.20.0.0/20, 10.20.16.0/20
  public_cidrs   = [for i, _ in var.azs : cidrsubnet(var.vpc_cidr, 8, 100 + i)] # 10.20.100.0/24, 10.20.101.0/24
  database_cidrs = [for i, _ in var.azs : cidrsubnet(var.vpc_cidr, 8, 200 + i)] # 10.20.200.0/24, 10.20.201.0/24
}

resource "aws_vpc" "main" {
  cidr_block = var.vpc_cidr

  # Both are needed for EKS nodes and for private DNS names of VPC endpoints.
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = "${var.project}-vpc-main" }
}

# Take over the default security group and leave it with no rules, so anything
# launched without an explicit group can neither send nor receive traffic.
resource "aws_default_security_group" "default" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "${var.project}-sg-default-deny" }
}

# ---------- Subnets ----------

resource "aws_subnet" "public" {
  count = length(var.azs)

  vpc_id            = aws_vpc.main.id
  availability_zone = var.azs[count.index]
  cidr_block        = local.public_cidrs[count.index]

  # Nothing here needs an automatic public IP: the NAT gateway uses an Elastic IP
  # and the ALB gets its own addresses.
  map_public_ip_on_launch = false

  tags = {
    Name = "${var.project}-vpc-public-${local.az_suffix[count.index]}"
    # Tells the AWS Load Balancer Controller to place internet-facing ALBs here.
    "kubernetes.io/role/elb" = "1"
  }
}

resource "aws_subnet" "private" {
  count = length(var.azs)

  vpc_id            = aws_vpc.main.id
  availability_zone = var.azs[count.index]
  cidr_block        = local.private_cidrs[count.index]

  tags = {
    Name = "${var.project}-vpc-private-${local.az_suffix[count.index]}"
    # Tells the AWS Load Balancer Controller to place internal load balancers here.
    "kubernetes.io/role/internal-elb" = "1"
  }
}

resource "aws_subnet" "database" {
  count = length(var.azs)

  vpc_id            = aws_vpc.main.id
  availability_zone = var.azs[count.index]
  cidr_block        = local.database_cidrs[count.index]

  tags = { Name = "${var.project}-vpc-database-${local.az_suffix[count.index]}" }
}
