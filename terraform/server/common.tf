terraform {
  required_version = "~> 1.17"
  backend "s3" {
    profile      = "maurin"
    bucket       = "terraform.maurin.io"
    key          = "server/terraform.tfstate"
    region       = "eu-west-1"
    use_lockfile = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.0"
    }
  }
}

provider "aws" {
  profile = "maurin"
  region  = "eu-west-1"
}
