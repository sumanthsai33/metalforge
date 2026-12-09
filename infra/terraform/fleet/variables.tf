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

variable "fleet_size" {
  description = "Number of servers the Auto Scaling group keeps running."
  type        = number
  default     = 2
}

variable "instance_type" {
  description = "EC2 instance type of a server. The smallest that runs the agent."
  type        = string
  default     = "t3.micro"
}

variable "api_audience" {
  description = "Audience the API expects in signed requests (METALFORGE_AUTH_AUDIENCE of the API)."
  type        = string
  default     = "metalforge-inventory-api"
}

variable "api_port" {
  description = "Port the inventory API pods listen on."
  type        = number
  default     = 8000
}

variable "termination_wait_seconds" {
  description = "How long a terminating server may take to remove its inventory record before AWS terminates it anyway."
  type        = number
  default     = 120
}
