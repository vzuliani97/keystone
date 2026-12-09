# App tier: an Auto Scaling group across both private app subnets, registered with the target group and kept at
# var.cpu_target average CPU by target tracking. No public IPs, no key pair, IMDSv2 only, encrypted disks.

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

locals {
  # default_tags do not reach instances launched by an Auto Scaling group, so they are repeated here.
  instance_tags = {
    Project     = "keystone"
    Environment = "portfolio-sandbox"
    Owner       = "vzuliani97"
    ExpiresAt   = var.expires_at
    RunId       = var.run_id
    ManagedBy   = "terraform"
  }
}

resource "aws_launch_template" "app" {
  name_prefix   = "${var.name}-app-"
  image_id      = data.aws_ssm_parameter.al2023.value
  instance_type = var.instance_type

  iam_instance_profile {
    arn = aws_iam_instance_profile.app.arn
  }

  vpc_security_group_ids = [aws_security_group.app.id]

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size           = 8
      volume_type           = "gp3"
      encrypted             = true
      delete_on_termination = true
    }
  }

  # One-minute EC2 metrics, so target tracking reacts within minutes instead of tens of minutes.
  monitoring {
    enabled = true
  }

  user_data = base64encode(templatefile("${path.module}/../instance/cloud-init.yaml.tftpl", {
    app_py     = file("${path.module}/../instance/keystone_app.py")
    region     = var.region
    db_host    = aws_db_instance.main.address
    db_name    = aws_db_instance.main.db_name
    secret_arn = aws_db_instance.main.master_user_secret[0].secret_arn
  }))

  tag_specifications {
    resource_type = "instance"
    tags          = merge(local.instance_tags, { Name = "${var.name}-app" })
  }

  tag_specifications {
    resource_type = "volume"
    tags          = merge(local.instance_tags, { Name = "${var.name}-app" })
  }
}

resource "aws_autoscaling_group" "app" {
  name                      = "${var.name}-app"
  min_size                  = var.asg_min
  max_size                  = var.asg_max
  desired_capacity          = var.asg_min
  vpc_zone_identifier       = aws_subnet.app[*].id
  target_group_arns         = [aws_lb_target_group.app.arn]
  health_check_type         = "ELB"
  health_check_grace_period = 90
  default_instance_warmup   = 60
  # Apply waits until the load balancer sees every instance as healthy.
  wait_for_elb_capacity = var.asg_min
  enabled_metrics       = ["GroupInServiceInstances", "GroupDesiredCapacity", "GroupPendingInstances", "GroupTerminatingInstances"]

  launch_template {
    id      = aws_launch_template.app.id
    version = aws_launch_template.app.latest_version
  }

  dynamic "tag" {
    for_each = local.instance_tags
    content {
      key                 = tag.key
      value               = tag.value
      propagate_at_launch = false # the launch template tags the instances
    }
  }
}

resource "aws_autoscaling_policy" "cpu" {
  name                   = "${var.name}-cpu-target"
  autoscaling_group_name = aws_autoscaling_group.app.name
  policy_type            = "TargetTrackingScaling"

  target_tracking_configuration {
    predefined_metric_specification {
      predefined_metric_type = "ASGAverageCPUUtilization"
    }
    target_value = var.cpu_target
  }
}
