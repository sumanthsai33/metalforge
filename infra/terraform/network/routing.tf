resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "${var.project}-vpc-igw" }
}

# ---------- Public: straight to the internet gateway ----------

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = { Name = "${var.project}-rtb-public" }
}

resource "aws_route_table_association" "public" {
  count = length(var.azs)

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# ---------- Private: outbound only, through one NAT gateway ----------

resource "aws_eip" "nat" {
  domain = "vpc"

  tags = { Name = "${var.project}-eip-nat" }
}

# One NAT gateway for the whole VPC (dev convention, about 0.05 USD an hour).
# If its AZ fails, private subnets in the other AZ lose internet access too.
# Production would run one per AZ. See docs/decisions.md (005).
resource "aws_nat_gateway" "main" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public[0].id

  tags = { Name = "${var.project}-nat-${local.az_suffix[0]}" }

  # The NAT gateway needs a working internet gateway to be useful.
  depends_on = [aws_internet_gateway.main]
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.main.id
  }

  tags = { Name = "${var.project}-rtb-private" }
}

resource "aws_route_table_association" "private" {
  count = length(var.azs)

  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

# ---------- Database: local VPC traffic only ----------

# No 0.0.0.0/0 route at all: the database cannot reach, or be reached from, the internet.
resource "aws_route_table" "database" {
  vpc_id = aws_vpc.main.id

  tags = { Name = "${var.project}-rtb-database" }
}

resource "aws_route_table_association" "database" {
  count = length(var.azs)

  subnet_id      = aws_subnet.database[count.index].id
  route_table_id = aws_route_table.database.id
}

# ---------- S3 gateway endpoint (free) ----------

# ECR stores image layers in S3. With this endpoint, image pulls from private
# subnets go to S3 directly instead of through the NAT gateway, which charges per GB.
resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]

  tags = { Name = "${var.project}-vpce-s3" }
}
