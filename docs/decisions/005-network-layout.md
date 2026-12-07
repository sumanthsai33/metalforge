# 005: Network layout (VPC, subnet tiers, NAT, flow logs)

**Status:** accepted (2026-12-07)

**Context:** EKS, RDS and the load balancer need a VPC. EKS requires at least two AZs. With the VPC
CNI every pod takes a VPC IP address, so pod subnets run out of addresses long before node subnets
would. Everything must be cheap enough to create and destroy each session.

**Options considered**
1. `terraform-aws-modules/vpc`: the usual production choice, but hundreds of lines of module code
   for 25 resources, and harder to explain line by line.
2. Hand-written resources: about 200 lines, every resource visible to Checkov and to a reviewer.
3. One NAT gateway per AZ (production) or one for the VPC (dev).

**Decision**
- Hand-written resources, `10.20.0.0/16` over `ap-south-1a` and `1b`, three tiers per AZ:
  public `/24` (ALB, NAT), private `/20` (EKS nodes and pods, 4,096 IPs each), database `/24`
  (RDS, with no route to the internet).
- One NAT gateway, plus a free S3 gateway endpoint so ECR image layers skip the NAT's per-GB charge.
- Default security group stripped of all rules. Flow logs (ALL traffic, 1-minute aggregation) to
  CloudWatch for 7 days, through a role that can write to that log group only.

**Tradeoff accepted**
- If `ap-south-1a` fails, private subnets in `1b` lose outbound internet too. Production: one NAT
  per AZ, at about 0.05 USD an hour each.
- 7-day log retention and CloudWatch-managed encryption instead of a customer KMS key (two Checkov
  skips, reasons in `flow-logs.tf`).
- Interface endpoints (ECR API, STS, CloudWatch) are not added: about 0.01 USD an hour each per AZ.
  Their traffic goes through the NAT instead.
