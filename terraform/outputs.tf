output "alb_dns" {
  value = aws_lb.main.dns_name
}

output "alb_arn_suffix" {
  value = aws_lb.main.arn_suffix
}

output "tg_arn" {
  value = aws_lb_target_group.app.arn
}

output "tg_arn_suffix" {
  value = aws_lb_target_group.app.arn_suffix
}

output "asg_name" {
  value = aws_autoscaling_group.app.name
}

output "db_identifier" {
  value = aws_db_instance.main.identifier
}

output "alb_logs_bucket" {
  value = aws_s3_bucket.alb_logs.id
}

output "vpc_id" {
  value = aws_vpc.main.id
}
