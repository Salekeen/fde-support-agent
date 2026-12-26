# One small EC2 instance that runs the whole stack with Docker Compose.
# Deliberately minimal for a first version; docs/architecture.md describes what replaces it at scale.
#
#   terraform init && terraform apply -var "ssh_public_key=$(cat ~/.ssh/fde_deploy.pub)"

terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}

variable "region" {
  type    = string
  default = "ap-south-1" # Mumbai: the closest AWS region to Dhaka
}

variable "instance_type" {
  type    = string
  default = "t3.micro"
}

variable "ssh_public_key" {
  type        = string
  description = "Public key allowed to log in as ec2-user. The private half is the CI deploy secret."
}

variable "ssh_cidr" {
  type        = string
  default     = "0.0.0.0/0" # GitHub's runners have no fixed address. Login is by key only; passwords are off.
  description = "Who may reach port 22."
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { project = "fde-support-agent", managed_by = "terraform" }
  }
}

data "aws_vpc" "default" {
  default = true
}

data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]
  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-kernel-*-x86_64"]
  }
  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

resource "aws_key_pair" "deploy" {
  key_name   = "fde-support-agent-deploy"
  public_key = var.ssh_public_key
}

resource "aws_security_group" "agent" {
  name        = "fde-support-agent"
  description = "HTTPS in, SSH for deploys. Postgres and the payment mock are not exposed."
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "HTTP (redirects to HTTPS, and certificate issue)"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "HTTPS"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "SSH, key only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_cidr]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "agent" {
  ami                    = data.aws_ami.al2023.id
  instance_type          = var.instance_type
  key_name               = aws_key_pair.deploy.key_name
  vpc_security_group_ids = [aws_security_group.agent.id]
  user_data              = file("${path.module}/user_data.sh")

  root_block_device {
    volume_size = 20
    volume_type = "gp3"
    encrypted   = true # the database lives on this disk
  }
  metadata_options {
    http_tokens = "required"
  }
  lifecycle {
    ignore_changes = [ami] # a newer AMI must not replace the machine (and its database) by surprise
  }
  tags = { Name = "fde-support-agent" }
}

resource "aws_eip" "agent" {
  instance = aws_instance.agent.id
  domain   = "vpc"
}

output "public_ip" {
  value = aws_eip.agent.public_ip
}

output "hostname" {
  description = "A name that resolves to the address, so Caddy can get a real HTTPS certificate without buying a domain."
  value       = "${replace(aws_eip.agent.public_ip, ".", "-")}.sslip.io"
}

output "url" {
  value = "https://${replace(aws_eip.agent.public_ip, ".", "-")}.sslip.io"
}
