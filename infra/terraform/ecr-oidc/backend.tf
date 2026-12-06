# Backend blocks cannot use variables, so these values are literal.
# The bucket is created by the bootstrap layer.
terraform {
  backend "s3" {
    bucket       = "metalforge-s3-tfstate-532041935241"
    key          = "ecr-oidc/terraform.tfstate"
    region       = "ap-south-1"
    profile      = "metalforge"
    encrypt      = true
    use_lockfile = true
  }
}
