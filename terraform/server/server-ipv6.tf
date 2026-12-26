# IPv6-only production host (issue #236), built next to aws_instance.this.
#
# It shares the default VPC with the current host, but has its own subnet and
# route table: the current host's subnet and routes do not change. It has no public IPv4 address: AWS bills those by the hour, whether they are
# auto-assigned or Elastic. IPv4 visitors come in through Cloudflare's proxy.

data "aws_ami" "al2023" {
  most_recent = true

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-arm64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }

  owners = ["amazon"]
}

resource "aws_vpc_ipv6_cidr_block_association" "this" {
  vpc_id                           = data.aws_vpc.selected.id
  assign_generated_ipv6_cidr_block = true
}

# The default VPC comes with an internet gateway, which also carries IPv6.
data "aws_internet_gateway" "default" {
  filter {
    name   = "attachment.vpc-id"
    values = [data.aws_vpc.selected.id]
  }
}

resource "aws_subnet" "ipv6" {
  vpc_id = data.aws_vpc.selected.id
  # Same zone as the current host, in case the reservation is zonal.
  availability_zone = aws_instance.this.availability_zone
  # Near the end of the VPC's range: the default subnets are at the start.
  cidr_block                      = cidrsubnet(data.aws_vpc.selected.cidr_block, 8, 240)
  ipv6_cidr_block                 = cidrsubnet(aws_vpc_ipv6_cidr_block_association.this.ipv6_cidr_block, 8, 0)
  assign_ipv6_address_on_creation = true
  map_public_ip_on_launch         = false

  tags = local.tags
}

# No 0.0.0.0/0 route: without a public IPv4 address it would lead nowhere.
resource "aws_route_table" "ipv6" {
  vpc_id = data.aws_vpc.selected.id

  route {
    ipv6_cidr_block = "::/0"
    gateway_id      = data.aws_internet_gateway.default.id
  }

  tags = local.tags
}

resource "aws_route_table_association" "ipv6" {
  subnet_id      = aws_subnet.ipv6.id
  route_table_id = aws_route_table.ipv6.id
}

resource "aws_security_group" "ipv6" {
  name   = "${local.name}-ipv6"
  vpc_id = data.aws_vpc.selected.id

  ingress {
    description      = "SSH"
    from_port        = 22
    to_port          = 22
    protocol         = "tcp"
    ipv6_cidr_blocks = ["::/0"]
  }

  ingress {
    description      = "HTTP from Cloudflare"
    from_port        = 80
    to_port          = 80
    protocol         = "tcp"
    ipv6_cidr_blocks = local.cloudflare_ipv6_ranges
  }

  ingress {
    description      = "HTTPS from Cloudflare"
    from_port        = 443
    to_port          = 443
    protocol         = "tcp"
    ipv6_cidr_blocks = local.cloudflare_ipv6_ranges
  }

  # Path MTU discovery needs "packet too big" messages.
  ingress {
    description      = "ICMPv6"
    from_port        = -1
    to_port          = -1
    protocol         = "icmpv6"
    ipv6_cidr_blocks = ["::/0"]
  }

  egress {
    from_port        = 0
    to_port          = 0
    protocol         = "-1"
    ipv6_cidr_blocks = ["::/0"]
  }

  tags = local.tags
}

resource "aws_instance" "ipv6" {
  ami                         = data.aws_ami.al2023.image_id
  instance_type               = "t4g.micro"
  subnet_id                   = aws_subnet.ipv6.id
  vpc_security_group_ids      = [aws_security_group.ipv6.id]
  key_name                    = aws_key_pair.tmaurin_change.key_name
  iam_instance_profile        = aws_iam_instance_profile.this.name
  associate_public_ip_address = false
  ipv6_address_count          = 1

  # Containers read the instance role's credentials through one more hop (the
  # Docker bridge), so the default limit of 1 would cut them off from S3.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  tags = merge(local.tags, { Name = "${local.name}-ipv6" })

  # The forum database lives on this instance's root disk.
  lifecycle {
    ignore_changes  = [ami]
    prevent_destroy = true
  }
}

output "ipv6_host_address" {
  description = "Address for the origin.geekattitude.org AAAA record (not proxied)"
  value       = aws_instance.ipv6.ipv6_addresses[0]
}
