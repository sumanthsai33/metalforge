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
  description = "S3 bucket holding Terraform state, used to read the other layers' outputs."
  type        = string
  default     = "metalforge-s3-tfstate-532041935241"
}

variable "identity_center_region" {
  description = "Region of the IAM Identity Center instance."
  type        = string
  default     = "us-east-1"
}

variable "argocd_admin_user" {
  description = "Identity Center user name that may administer Argo CD. Set in terraform.tfvars (git-ignored)."
  type        = string
}

variable "agent_inference_profile" {
  description = "Bedrock inference profile the AI agent may call. The in. profile keeps requests inside India."
  type        = string
  default     = "in.anthropic.claude-haiku-4-5-20251001-v1:0"
}

variable "agent_model" {
  description = "Bedrock foundation model behind that profile. The agent may call this one model and no other."
  type        = string
  default     = "anthropic.claude-haiku-4-5-20251001-v1:0"
}
