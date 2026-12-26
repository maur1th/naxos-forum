resource "aws_s3_bucket" "tf" {
  bucket = "terraform.maurin.io"

  lifecycle {
    prevent_destroy = true
  }
}

# Versioning is already on: adopt it instead of creating it.
import {
  to = aws_s3_bucket_versioning.tf
  id = "terraform.maurin.io"
}

resource "aws_s3_bucket_versioning" "tf" {
  bucket = aws_s3_bucket.tf.bucket

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "tf" {
  bucket = aws_s3_bucket.tf.bucket

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
