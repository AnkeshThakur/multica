# This app is tools-cluster only, but follows the same image-name and immutable
# SHA-tag convention as admin so ArgoCD receives a real manifest change.
variable "APP_IMAGE_BASE" {
  default = "ghcr.io/g2crowd/agentfarm-feedback"
}

variable "ENVIRONMENT" {
  default = "prod"
}

variable "IMG_SHA" {
  default = "latest"
}

target "default" {
  context    = "."
  dockerfile = "Dockerfile.agent-feedback"
  platforms  = ["linux/arm64"]
  tags       = ["${APP_IMAGE_BASE}-${ENVIRONMENT}:${IMG_SHA}"]
  cache-from = ["type=gha,scope=agent-feedback"]
  cache-to   = ["type=gha,scope=agent-feedback,mode=max"]
}
