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

variable "state_bucket" {
  description = "S3 bucket holding Terraform state, used to read the network layer's outputs."
  type        = string
  default     = "metalforge-s3-tfstate-532041935241"
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version. Use one in standard support to avoid extended-support fees."
  type        = string
  default     = "1.37"
}

variable "public_access_cidrs" {
  description = "Addresses allowed to reach the public Kubernetes API endpoint. Set in terraform.tfvars (git-ignored), e.g. your own IP as a /32."
  type        = list(string)

  # Fail closed: 198.51.100.0/24 is reserved for documentation (RFC 5737) and is used by nobody,
  # so a missing terraform.tfvars locks everyone out instead of opening the API.
  default = ["198.51.100.0/24"]

  validation {
    # AWS treats an empty list as 0.0.0.0/0, so both are refused.
    condition     = length(var.public_access_cidrs) > 0 && !contains(var.public_access_cidrs, "0.0.0.0/0")
    error_message = "The Kubernetes API must not be open to the whole internet (an empty list means 0.0.0.0/0)."
  }
}

variable "node_capacity_type" {
  description = "SPOT for day-to-day work (about 70 percent cheaper), ON_DEMAND for demos that must not lose a node."
  type        = string
  default     = "SPOT"

  validation {
    condition     = contains(["SPOT", "ON_DEMAND"], var.node_capacity_type)
    error_message = "Must be SPOT or ON_DEMAND."
  }
}

variable "node_instance_types" {
  description = "Instance types for the node group. Several types of the same size make Spot capacity easier to find."
  type        = list(string)
  default     = ["t3a.medium", "t3.medium"]
}

variable "node_desired_size" {
  description = "Number of worker nodes to start with. Two cannot hold the platform and its monitoring."
  type        = number
  default     = 3
}

variable "node_min_size" {
  description = "Fewest worker nodes the group may shrink to."
  type        = number
  default     = 1
}

variable "node_max_size" {
  description = "Most worker nodes the group may grow to."
  type        = number
  default     = 3
}

variable "node_disk_gb" {
  description = "Root disk size of each worker node, in GB."
  type        = number
  default     = 20
}

variable "log_retention_days" {
  description = "Days to keep EKS control-plane logs in CloudWatch."
  type        = number
  default     = 7
}
