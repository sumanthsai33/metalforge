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
