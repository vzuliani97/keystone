# Keystone

[![ci](https://github.com/vzuliani97/keystone/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/vzuliani97/keystone/actions/workflows/ci.yml)

A three-tier web application on AWS, designed as a solutions architect would hand it to a team: an **Application Load
Balancer** in two Availability Zones, an **Auto Scaling group** of EC2 instances in private subnets, and **RDS
PostgreSQL** in its own subnets. No NAT gateway: the private tiers reach AWS through **VPC endpoints** and have no
route to the internet. Least-privilege **IAM**, a database password that only **Secrets Manager** knows, **CloudWatch**
alarms and a dashboard. Everything is **Terraform**, and one workflow run builds it, attacks its resilience, loads it
until it scales, and destroys it. Personal portfolio project.

**Read first:** [docs/architecture.md](docs/architecture.md): requirements, design, decisions with their
alternatives and costs, a Well-Architected checklist, and how each requirement is tested. The three trade-offs I
would expect a reviewer to question are written up as ADRs:
[endpoints instead of NAT](docs/adr/0001-endpoints-instead-of-nat.md),
[single-AZ database](docs/adr/0002-single-az-database.md) and
[HTTP in the rehearsal](docs/adr/0003-http-in-the-rehearsal.md).

## What the rehearsal proves

| Claim | Check |
|---|---|
| Survives losing an instance | One instance terminated under 5 requests/s that hit the database; non-200 responses counted; time until two healthy targets again |
| Spans two AZs | Instances in 2 AZs; requests through the ALB answered from both |
| Scales with load | k6 drives CPU-heavy requests; time until desired capacity rises and until the new instance serves |
| Private tiers are private | No public IPs; no NAT; from inside an instance, internet HTTPS fails while the S3-endpoint package is present |
| Each tier only trusts the one in front | Database security group has no CIDR rules; it only references the app tier |
| Database is locked down | Not publicly accessible, encrypted, TLS forced, password only in Secrets Manager |
| Nothing left behind | 14 resource types checked after destroy |

Results: [evidence](evidence/index.json) and the latest
[rehearsal run](https://github.com/vzuliani97/keystone/actions/workflows/rehearsal.yml).

## Layout

```
terraform/   network (3 tiers × 2 AZs, endpoints, flow logs), security groups, ALB, launch template + ASG, RDS, IAM, CloudWatch
instance/    cloud-init and the app (Python stdlib + psycopg2)
load/        k6 script for the scaling drill
scripts/     ssm-run.sh: run a command on an instance through SSM and return its output
.github/     ci.yml (tests, shellcheck, terraform validate, Checkov, Gitleaks); rehearsal.yml (the AWS run)
```

AI-assisted implementation (Claude); design decisions and runs reviewed by the author. MIT licensed.
