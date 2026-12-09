# ADR 0002: single-AZ database in the rehearsal

Status: accepted for the rehearsal; production would reverse it. 2026-12-09

## Context

The web and app tiers survive the loss of an AZ. The database is the remaining single point of failure.

## Options

1. **Single-AZ db.t3.micro** (USD 0.018/h, free tier). An AZ or instance failure means a restore: RPO up to about
   5 minutes with point-in-time recovery, RTO in the tens of minutes.
2. **Multi-AZ instance** (USD 0.036/h). Synchronous standby in the other AZ, automatic failover in about 1–2 minutes,
   no data loss for committed transactions. Same endpoint name after failover.
3. **Multi-AZ cluster with two readable standbys**, or **Aurora**. Faster failover and read scaling, several times
   the cost.

## Decision

Option 1 for the rehearsal. It is free-tier, and the sandbox boundary denies Multi-AZ to keep the account cheap.

## Consequences

- The architecture is ready for option 2: the DB subnet group already spans both data subnets, so it is
  `multi_az = true` and an apply, with no network change.
- The app handles a database outage without taking the fleet down: `/health` does not touch the database, so
  instances stay in the load balancer and answer 503 on database routes until it is back.
- For production I would take option 2 and test the failover with a forced reboot, measuring the error window the
  same way the instance-kill drill does.
