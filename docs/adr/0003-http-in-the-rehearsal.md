# ADR 0003: plain HTTP on the load balancer in the rehearsal

Status: accepted for the rehearsal only. 2026-12-09

## Context

An ACM certificate needs a domain name and DNS validation. The stack exists for about 45 minutes and its load
balancer has only the AWS-generated DNS name, which ACM cannot issue a certificate for.

## Decision

HTTP on port 80, with the listener's security group open to the GitHub runner's /32 only, so nobody else can reach
it while it exists. Traffic from the load balancer to the app tier is HTTP inside the VPC.

## Consequences

- Synthetic data only travels over this path; no credentials or personal data.
- Checkov findings CKV_AWS_2, CKV_AWS_103, CKV2_AWS_20 and CKV_AWS_378 are skipped with a pointer to this ADR.
- Production: a record in Route 53, an ACM certificate, an HTTPS listener with a current TLS policy, port 80
  redirecting to 443, and AWS WAF with the managed common rule set in front.
