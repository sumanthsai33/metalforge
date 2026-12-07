variable "region" {
  description = "AWS region for all resources in this layer."
  type        = string
  default     = "ap-south-1"
}

variable "aws_profile" {
  description = "AWS CLI profile (IAM Identity Center) used to authenticate. Never an access key."
  type        = string
  default     = "metalforge"
}

variable "project" {
  description = "Value of the Project tag and the prefix of every resource name."
  type        = string
  default     = "metalforge"
}

variable "env" {
  description = "Value of the Env tag."
  type        = string
  default     = "dev"
}

variable "vpc_cidr" {
  description = "Address range of the VPC. A /16 leaves room for large pod subnets."
  type        = string
  default     = "10.20.0.0/16"
}

variable "azs" {
  description = "Availability zones to spread subnets over. EKS needs at least two."
  type        = list(string)
  default     = ["ap-south-1a", "ap-south-1b"]
}

variable "flow_log_retention_days" {
  description = "Days to keep VPC flow logs in CloudWatch before they expire."
  type        = number
  default     = 7
}
