# Read by later layers (eks, data) through terraform_remote_state, so no ID is hardcoded.

output "vpc_id" {
  description = "ID of the VPC."
  value       = aws_vpc.main.id
}

output "vpc_cidr" {
  description = "Address range of the VPC, for security group rules."
  value       = aws_vpc.main.cidr_block
}

output "public_subnet_ids" {
  description = "Public subnets, one per AZ: ALB and NAT gateway."
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "Private subnets, one per AZ: EKS nodes and pods."
  value       = aws_subnet.private[*].id
}

output "database_subnet_ids" {
  description = "Database subnets, one per AZ: RDS, no internet route."
  value       = aws_subnet.database[*].id
}

output "nat_public_ip" {
  description = "Public IP that all outbound traffic from private subnets appears to come from."
  value       = aws_eip.nat.public_ip
}
