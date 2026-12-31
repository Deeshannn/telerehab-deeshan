terraform {
  required_version = ">= 1.11"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # Terraform keeps its memory (the "state") here. Create the bucket first: Phase 11, step 2.4.
  backend "s3" {
    key          = "telerehab/terraform.tfstate"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { Project = "telerehab" } }
}

data "aws_caller_identity" "me" {}
