data "aws_ami" "amazon_linux" {
  most_recent = true

  filter {
    name   = "name"
    values = ["amzn2-ami-hvm-2.0.*-arm64-gp2"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }

  owners = ["137112412989"]
}

data "aws_subnets" "selected" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.selected.id]
  }
}

resource "random_shuffle" "subnet_ids" {
  input        = data.aws_subnets.selected.ids
  result_count = 1

  # A new draw would move the instance to another subnet, which replaces it.
  lifecycle {
    ignore_changes = [input]
  }
}

resource "aws_instance" "this" {
  ami                    = data.aws_ami.amazon_linux.image_id
  instance_type          = "t4g.micro"
  subnet_id              = random_shuffle.subnet_ids.result[0]
  vpc_security_group_ids = [aws_security_group.this.id]
  key_name               = aws_key_pair.tmaurin_change.key_name
  iam_instance_profile   = aws_iam_instance_profile.this.name

  tags = local.tags

  # The forum database lives on this instance's root disk.
  lifecycle {
    ignore_changes  = [ami]
    prevent_destroy = true
  }
}

resource "aws_eip" "this" {
  instance = aws_instance.this.id
  domain   = "vpc"

  tags = local.tags
}
