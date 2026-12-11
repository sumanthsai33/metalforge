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

variable "github_owner" {
  description = "GitHub user or organisation that owns the repository allowed to push images."
  type        = string
  default     = "sumanthsai33"
}

variable "github_repo" {
  description = "GitHub repository name allowed to push images."
  type        = string
  default     = "metalforge"
}

variable "github_owner_id" {
  description = "Numeric GitHub ID of the owner. GitHub puts it in the OIDC sub claim (owner@id), so it must match exactly."
  type        = string
  default     = "96521315"
}

variable "github_repo_id" {
  description = "Numeric GitHub ID of the repository, as it appears in the OIDC sub claim (repo@id)."
  type        = string
  default     = "1483679759"
}

variable "github_branch" {
  description = "Only workflow runs on this branch may assume the push role."
  type        = string
  default     = "main"
}

variable "images_to_keep" {
  description = "How many images ECR keeps; older ones expire so storage cost stays flat."
  type        = number
  default     = 10
}

variable "alert_email" {
  description = "Who receives alerts. Set in a git-ignored terraform.tfvars; empty for no subscription."
  type        = string
  default     = ""
}
