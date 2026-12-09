# Data tier: RDS PostgreSQL in the two data subnets. Single-AZ db.t3.micro by decision (free tier, and the
# sandbox boundary denies Multi-AZ); the cost and recovery trade-off is in docs/adr/0002-single-az-database.md.
# The master password never leaves AWS: RDS keeps it in Secrets Manager and the app reads it through the endpoint.

resource "aws_db_subnet_group" "main" {
  name       = var.name
  subnet_ids = aws_subnet.db[*].id
}

resource "aws_db_parameter_group" "main" {
  name   = "${var.name}-pg${var.db_engine_version}"
  family = "postgres${var.db_engine_version}"

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
  parameter {
    name  = "log_min_duration_statement"
    value = "500"
  }
}

# Created here so that destroy removes it; RDS would otherwise create it with no retention and leave it behind.
resource "aws_cloudwatch_log_group" "rds" {
  #checkov:skip=CKV_AWS_158:Default CloudWatch Logs encryption; a KMS key would outlive the run
  #checkov:skip=CKV_AWS_338:Short retention on purpose: the rehearsal is gone in an hour
  name              = "/aws/rds/instance/${var.name}/postgresql"
  retention_in_days = 3
}

resource "aws_db_instance" "main" {
  #checkov:skip=CKV_AWS_157:Single-AZ by decision; ADR 0002.
  #checkov:skip=CKV_AWS_293:Deletion protection would stop the rehearsal from tearing the stack down.
  #checkov:skip=CKV_AWS_118:Enhanced monitoring adds a role and cost; standard RDS metrics cover the drills.
  #checkov:skip=CKV_AWS_353:Performance Insights is out of scope for a 40-minute rehearsal.
  #checkov:skip=CKV_AWS_354:No Performance Insights, so no key for it.
  identifier                          = var.name
  engine                              = "postgres"
  engine_version                      = var.db_engine_version
  instance_class                      = var.db_instance_class
  allocated_storage                   = 20
  storage_type                        = "gp3"
  storage_encrypted                   = true
  db_name                             = "app"
  username                            = "keystone_admin"
  manage_master_user_password         = true
  iam_database_authentication_enabled = true
  db_subnet_group_name                = aws_db_subnet_group.main.name
  parameter_group_name                = aws_db_parameter_group.main.name
  vpc_security_group_ids              = [aws_security_group.db.id]
  publicly_accessible                 = false
  multi_az                            = false
  backup_retention_period             = 1
  copy_tags_to_snapshot               = true
  auto_minor_version_upgrade          = true
  apply_immediately                   = true
  deletion_protection                 = false
  skip_final_snapshot                 = true
  enabled_cloudwatch_logs_exports     = ["postgresql"]

  depends_on = [aws_cloudwatch_log_group.rds]
}
