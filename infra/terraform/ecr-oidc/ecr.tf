resource "aws_ecr_repository" "api" {
  #checkov:skip=CKV_AWS_136:AES256 is enough for a dev registry; a customer KMS key costs about 1 USD a month and adds key-policy upkeep. See docs/decisions.md (004).
  name = "${var.project}-ecr-api"

  # A tag always points at one image, so a deployed tag can never change underneath us.
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

resource "aws_ecr_lifecycle_policy" "api" {
  repository = aws_ecr_repository.api.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep only the newest ${var.images_to_keep} images"
      selection = {
        tagStatus   = "any"
        countType   = "imageCountMoreThan"
        countNumber = var.images_to_keep
      }
      action = { type = "expire" }
    }]
  })
}
