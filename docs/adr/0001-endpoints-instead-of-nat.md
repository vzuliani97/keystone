# ADR 0001: VPC endpoints instead of a NAT gateway

Status: accepted, 2026-12-09

## Context

The app and data tiers live in private subnets. The app tier needs, from outside the VPC: operating system packages
at boot, the database password from Secrets Manager, and Systems Manager for operator access. Nothing else.

## Options

1. **One NAT gateway** (USD 0.045/h ≈ 33/month plus USD 0.045/GB). Cheapest general egress, but a single-AZ
   dependency: if its AZ fails, the other AZ's instances lose egress too.
2. **One NAT gateway per AZ** (≈ 66/month plus data). Resilient general egress.
3. **No NAT. S3 gateway endpoint (free) plus interface endpoints** for `ssm`, `ssmmessages`, `ec2messages` and
   `secretsmanager` in both AZs (USD 0.01/h each per AZ ≈ 58/month plus USD 0.01/GB).

## Decision

Option 3. The Amazon Linux 2023 repositories are served from S3, so `dnf` works through the gateway endpoint, and the
three AWS APIs the tier calls have interface endpoints. The result is a tier with **no route to the internet at
all**: a compromised process cannot download tools or send data out, which a NAT gateway would allow. The sandbox
permissions boundary also denies `ec2:CreateNatGateway`.

## Consequences

- It is a security choice, not a saving: about USD 58/month against 33 for one NAT. With more services (ECR, logs,
  KMS…) the endpoint count grows and the comparison gets worse; at that point centralized endpoints in a shared
  services VPC, or a NAT gateway with egress filtering (Network Firewall), are the usual answers.
- Every new AWS dependency of the app needs an endpoint and a security group rule, or it fails. That failure is loud
  and early, which I prefer to silent egress.
- Third-party APIs are unreachable by design. A workload that needs them needs a NAT gateway or a proxy.
- The rehearsal proves the boundary from inside an instance: the package from the S3 endpoint is installed, and an
  HTTPS request to the internet fails.
