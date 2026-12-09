variable "region" {
  description = "Sandbox region."
  type        = string
  default     = "us-east-2"
}

variable "name" {
  description = "Prefix for every resource name."
  type        = string
  default     = "keystone"
}

variable "permissions_boundary_arn" {
  description = "Boundary that every IAM role created here must carry."
  type        = string
}

variable "expires_at" {
  description = "Date (YYYY-MM-DD) after which anything still tagged with it is safe to delete."
  type        = string
}

variable "run_id" {
  description = "Workflow run that created the stack."
  type        = string
  default     = "local"
}

variable "allowed_client_cidrs" {
  description = "Who may reach the load balancer. The rehearsal passes the runner's /32 only."
  type        = list(string)
}

variable "instance_type" {
  description = "App tier instance type (free-tier sizes only; the boundary enforces it too)."
  type        = string
  default     = "t3.micro"
}

variable "asg_min" {
  type    = number
  default = 2
}

variable "asg_max" {
  type    = number
  default = 4
}

variable "cpu_target" {
  description = "Average CPU the scaling policy keeps the app tier at."
  type        = number
  default     = 50
}

variable "db_instance_class" {
  type    = string
  default = "db.t3.micro"
}

variable "db_engine_version" {
  description = "PostgreSQL major version; RDS picks the latest minor."
  type        = string
  default     = "17"
}

variable "alarm_email" {
  description = "Optional address subscribed to the alarm topic."
  type        = string
  default     = ""
}
