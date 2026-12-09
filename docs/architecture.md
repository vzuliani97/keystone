# Keystone: architecture

A classic three-tier web application on AWS, designed the way the AWS Solutions Architect – Associate exam frames
it: secure, resilient, high-performing and cost-optimized. Requirements come first, then the design, the decisions
with what they cost, and how each claim is tested in a real AWS account.

## Requirements

| # | Requirement | Pillar |
|---|---|---|
| R1 | The app keeps serving if one instance dies; a replacement is serving within 5 minutes | Reliability |
| R2 | The web and app tiers span two Availability Zones | Reliability |
| R3 | Capacity follows load: the app tier adds instances when CPU stays above target, within a bounded maximum | Performance, cost |
| R4 | Only the load balancer is reachable from the internet; app servers and the database have no public address and no route to the internet | Security |
| R5 | Each tier accepts traffic only from the tier in front of it | Security |
| R6 | No database password in code, user data, Terraform variables or CI; the database forces TLS and is encrypted at rest | Security |
| R7 | No SSH; operators use SSM, authenticated by IAM and logged | Security, operations |
| R8 | Operators see errors, latency, unhealthy hosts and database pressure on one dashboard and are alerted | Operations |
| R9 | A full rehearsal costs cents, and destroy leaves nothing behind | Cost, operations |

Out of scope, stated so nobody assumes it: a Multi-AZ database (ADR 0002), HTTPS with a real domain (ADR 0003),
WAF, multiple regions, and a CI/CD pipeline for application releases.

## Design

```mermaid
flowchart TB
  U[Client<br/>runner /32 in the rehearsal] -- "HTTP :80" --> ALB
  subgraph VPC["VPC 10.60.0.0/16"]
    subgraph AZa["us-east-2a"]
      PA["public 10.60.0.0/24"]
      AA["app 10.60.10.0/24<br/>EC2 t3.micro"]
      DA["data 10.60.20.0/24<br/>RDS PostgreSQL (primary)"]
    end
    subgraph AZb["us-east-2b"]
      PB["public 10.60.1.0/24"]
      AB["app 10.60.11.0/24<br/>EC2 t3.micro"]
      DB["data 10.60.21.0/24<br/>(standby slot, unused)"]
    end
    ALB["Application Load Balancer<br/>in both public subnets"]
    ASG{{"Auto Scaling group 2–4<br/>target tracking on CPU"}}
    EP["Interface endpoints (both AZs)<br/>ssm, ssmmessages, ec2messages, secretsmanager"]
    S3E[("S3 gateway endpoint")]
  end
  ALB -- ":8080" --> AA & AB
  ASG -.-> AA & AB
  AA & AB -- ":5432 TLS" --> DA
  AA & AB -- ":443" --> EP
  AA & AB -- "dnf over :443" --> S3E
  ALB -- "access logs" --> L[(S3 log bucket)]
  CW["CloudWatch<br/>dashboard, 6 alarms, SNS"]
```

**Tiers and subnets (R2, R4).** Three subnet tiers in two AZs. Only the public subnets route to the internet gateway,
and only the load balancer lives there. The app and data subnets share a route table with no default route at all:
the only ways out are the VPC itself and the S3 gateway endpoint. App servers have no public IP and no key pair.

**Security groups chained by reference (R5).** `alb` admits port 80 from the allowed CIDRs and may only talk to `app`
on 8080. `app` admits 8080 from `alb` only, and may only talk to `db` on 5432, to `endpoints` on 443 and to the S3
prefix list on 443. `db` admits 5432 from `app` only. The rules point at security groups, not CIDRs, so an instance
the Auto Scaling group adds is covered the moment it starts. The default security group of the VPC allows nothing.

**No NAT gateway (R4).** The app tier needs exactly three things from outside the VPC: packages at boot, the database
secret, and Systems Manager. Packages come from the Amazon Linux repositories, which are hosted in S3 and reached
through the free gateway endpoint. Secrets Manager and SSM are reached through interface endpoints with private DNS.
Anything else, such as a compromised process calling out to the internet, has nowhere to go, and the rehearsal
proves it from inside an instance. This is a security decision more than a cost one (ADR 0001).

**Compute (R1, R3).** A launch template (Amazon Linux 2023, IMDSv2 required with hop limit 1, encrypted gp3,
detailed monitoring) and an Auto Scaling group of 2–4 instances across both app subnets. The group uses the load
balancer's health check, so an instance that stops answering `/health` is replaced, not just one whose hardware
failed. Apply waits until both instances are healthy in the target group. A target-tracking policy keeps average CPU
at the target; the rehearsal lowers it to 30% because the demo app is single-process Python and tops out at one of
two vCPUs (50%).

**Load balancer.** The target group checks `/health` every 5 seconds and drains in 20 seconds, to make the drills
quick. `/health` deliberately does not touch the database: if it did, a database blip would fail every instance's
health check at once and the load balancer would have nothing to send traffic to. `/ready` is the deeper check, used
by the rehearsal. Invalid headers are dropped, and access logs go to a private, TLS-only, 7-day bucket.

**Database (R6).** RDS PostgreSQL 17, db.t3.micro, 20 GiB gp3, encrypted, not publicly accessible, in a subnet group
spanning both data subnets so it can be converted to Multi-AZ without moving. A parameter group forces TLS and logs
statements slower than 500 ms; PostgreSQL logs go to CloudWatch with a 3-day retention set by Terraform (otherwise RDS
creates the log group with no expiry and destroy leaves it behind). The master password is generated and stored by
RDS in Secrets Manager (`manage_master_user_password`), so it never appears in Terraform, user data or CI. The
instance role may read that one secret; the app reads it at first use and again if PostgreSQL rejects it after a
rotation.

**Operations (R7, R8).** SSM only, no SSH. Six alarms to an SNS topic: load balancer 5xx, target 5xx, any unhealthy
host, p95 latency above 1 s for 3 minutes, database CPU above 80% for 5 minutes, and database free storage under
2 GiB. One dashboard shows requests and errors, p95 latency, healthy targets against desired capacity, and CPU for
both tiers. VPC flow logs record rejected traffic.

## Decisions and alternatives

| Decision | Chosen | Alternatives | Why |
|---|---|---|---|
| Egress from private subnets | Interface endpoints + S3 gateway endpoint, no NAT | One NAT gateway; one per AZ | Removes internet egress entirely. Not cheaper here: 4 endpoints × 2 AZs ≈ USD 58/month against USD 33 for one NAT (a single-AZ dependency) or USD 66 for two. [ADR 0001](adr/0001-endpoints-instead-of-nat.md) |
| Database availability | Single-AZ, daily automated backup | Multi-AZ instance; Multi-AZ cluster; Aurora | Multi-AZ doubles the instance cost and is outside the free tier; the sandbox boundary denies it. RPO up to 5 minutes (point-in-time restore), RTO is a restore (tens of minutes). For production I would turn Multi-AZ on: a one-line change, same subnet group. [ADR 0002](adr/0002-single-az-database.md) |
| Transport | HTTP on the ALB, limited to the runner's /32 | HTTPS with ACM | ACM needs a domain to validate; the stack lives 45 minutes. Production: ACM certificate, HTTPS listener with a modern TLS policy, port 80 redirecting. [ADR 0003](adr/0003-http-in-the-rehearsal.md) |
| Database credentials | RDS-managed secret in Secrets Manager | Password in Terraform state; IAM database authentication | Managed secret: generated, rotated, never in state. IAM auth is enabled too, and is the next step (short-lived tokens, no secret at all), but it needs a database user created with the master login first. |
| Scaling signal | Target tracking on average CPU | Requests per target; step scaling; scheduled | CPU is what saturates for this app. Requests per target is better when request cost is uniform; step scaling gives more control at the cost of tuning. |
| Instance health | ELB health check on `/health` (no DB) | EC2 status checks only; deep check on `/ready` | EC2 checks miss a hung process. A deep check turns a database outage into a full fleet replacement. |
| Encryption keys | AWS-managed keys (RDS, Secrets Manager, EBS) | Customer-managed KMS keys | A CMK costs USD 1/month and outlives the stack by at least 7 days. For regulated data I would use CMKs for key-policy separation and audit. |

## Cost

us-east-2 on-demand prices, checked 2026-12-09, before free-tier allowances.

| Item | If left running (per month) | Per rehearsal (~1 h) |
|---|---|---|
| 4 interface endpoints × 2 AZs (USD 0.01/h each) | ≈ 58.40 | ≈ 0.08 |
| Application Load Balancer (USD 0.0225/h + LCUs) | ≈ 16.50 | ≈ 0.03 |
| 2 × t3.micro (USD 0.0104/h) + detailed monitoring | ≈ 19.40 | ≈ 0.04 (up to 4 instances) |
| RDS db.t3.micro PostgreSQL (USD 0.018/h) + 20 GiB gp3 | ≈ 15.40 | ≈ 0.02 |
| Public IPv4 on the ALB (2 × USD 0.005/h) | ≈ 7.30 | ≈ 0.01 |
| Secrets Manager, CloudWatch alarms, logs, S3 | ≈ 2 | < 0.01 |
| **Total** | **≈ 119** | **≈ 0.20** |

The free tier covers the EC2, RDS, ALB and IPv4 lines for a new account, so a rehearsal costs roughly the endpoint
hours. Left running, the endpoints are half the bill: the first thing to revisit at scale, for example by
centralizing endpoints in a shared VPC, or by placing them in one AZ if the workload can tolerate it.

## Well-Architected checklist

| Pillar | What is in place | What is missing on purpose |
|---|---|---|
| Operational excellence | Everything in Terraform; one workflow builds, tests and destroys; dashboard and alarms; SSM instead of SSH | Runbooks per alarm; application release pipeline |
| Security | No public instances or database; security groups chained by reference; no internet egress; IMDSv2; encrypted EBS, RDS and S3; managed DB secret; TLS forced on the database; least-privilege instance role; OIDC deploys with a permissions boundary | HTTPS on the ALB (ADR 0003); WAF; CMKs |
| Reliability | Two AZs; ASG replaces unhealthy instances by ELB health; health check independent of the database; automated DB backups | Multi-AZ database (ADR 0002) |
| Performance efficiency | Target tracking scale-out; burstable instances sized for the load | Caching tier; read replica |
| Cost optimization | Free-tier sizes; ephemeral environment; log retention set everywhere; costs documented per line | Savings Plans and right-sizing data (not meaningful for a 1-hour stack) |
| Sustainability | Nothing runs between rehearsals | — |

## How each requirement is tested

The `rehearsal` workflow runs all of this against the sandbox account and records the results in `reports/`.

| Req | Test |
|---|---|
| R1 | Terminate one instance with the EC2 API while 5 requests per second hit `/api/notes` (which touches the database); count non-200 responses and time until two healthy targets exist again, neither being the victim |
| R2 | Instances found in 2 distinct AZs; 40 requests through the ALB answered from both AZs |
| R3 | k6 at 8 CPU-heavy requests per second; record when desired capacity rises and when the new capacity is healthy |
| R4 | No instance has a public IP; no NAT gateway in the VPC; from inside an instance an HTTPS request to the internet fails, while the package installed through the S3 endpoint is present |
| R5 | The database security group has no CIDR rules |
| R6 | Database not publicly accessible and encrypted; app reads and writes notes, so it got the password from Secrets Manager |
| R7 | All in-instance checks run through SSM Run Command; no key pair exists |
| R8 | Unhealthy-host alarm history recorded during the instance kill |
| R9 | After destroy, each service is asked directly for anything left: instances, VPCs, volumes, launch templates, load balancers, target groups, Auto Scaling groups, DB instances, DB secrets, buckets, log groups, alarms, IAM roles |
