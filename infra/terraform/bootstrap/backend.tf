# Backend blocks cannot use variables, so these values are literal.
# This layer stores its own state in the bucket it created (see docs/decisions.md (002)).
terraform {
  backend "s3" {
    bucket       = "metalforge-s3-tfstate-532041935241"
    key          = "bootstrap/terraform.tfstate"
    region       = "ap-south-1"
    profile      = "metalforge"
    encrypt      = true
    use_lockfile = true # native S3 locking, no DynamoDB table needed
  }
}
