# Runbooks

One entry per alarm in `terraform/cloudwatch.tf`. Each says what the alarm means for a user, what to look at first,
the usual causes and how to mitigate. Commands assume `AWS_REGION` is set and the stack name is `keystone`.

```bash
TG=$(aws elbv2 describe-target-groups --names keystone-app --query 'TargetGroups[0].TargetGroupArn' --output text)
ASG=keystone-app
```

## keystone-unhealthy-host

**Meaning.** At least one instance failed two consecutive `/health` checks (5 s apart). The load balancer has already
stopped sending it traffic; the Auto Scaling group will replace it after the 90 s grace period. Users notice nothing
unless the remaining capacity is too small.

**First look.**
```bash
aws elbv2 describe-target-health --target-group-arn "$TG" \
  --query 'TargetHealthDescriptions[].[Target.Id,TargetHealth.State,TargetHealth.Reason]' --output table
aws autoscaling describe-scaling-activities --auto-scaling-group-name "$ASG" --max-items 5 \
  --query 'Activities[].[StartTime,StatusCode,Description]' --output table
```

**Usual causes.** Instance terminated or impaired (replacement already in progress); the app process crashed
(systemd restarts it within 2 s, so a repeat means a crash loop); a new launch template version that does not boot.

**Mitigate.** If one instance: let the group replace it and confirm a new target turns healthy. If every new instance
fails: it is the launch template. Look at one through SSM before it is replaced:
```bash
aws ssm start-session --target <instance-id>
sudo journalctl -u keystone-app --no-pager | tail -50; sudo tail -50 /var/log/cloud-init-output.log
```
Roll back by pointing the group at the previous template version, then start an instance refresh.

## keystone-elb-5xx

**Meaning.** The load balancer itself answered 5xx: 502 (a target reset or closed the connection), 503 (no healthy
target) or 504 (a target did not answer within the 30 s idle timeout). Users see errors.

**First look.** Healthy target count (above). If zero, this is an outage: go to *Mitigate*. Otherwise check which code
dominates in the ALB access logs (`s3://keystone-alb-logs-*/alb/AWSLogs/`), field `elb_status_code`.

**Usual causes.** All targets unhealthy (503); instances killed mid-request during a scale-in or replacement (502,
short burst; the instance-kill drill measures this); requests longer than the idle timeout (504).

**Mitigate.** No healthy targets: raise desired capacity and check the unhealthy-host runbook. A short 502 burst
during a replacement is expected; if it repeats on every scale-in, add a lifecycle hook so instances drain before they
terminate.

## keystone-target-5xx

**Meaning.** The app answered 5xx. In this app that is almost always 503 "database unavailable" from a route that
needs PostgreSQL; `/health` never touches the database, so instances stay in service.

**First look.**
```bash
curl -s http://<alb-dns>/ready
aws rds describe-db-instances --db-instance-identifier keystone \
  --query 'DBInstances[0].[DBInstanceStatus,Endpoint.Address]' --output text
aws logs tail /aws/rds/instance/keystone/postgresql --since 15m
```

**Usual causes.** Database restarting or in maintenance; the managed password rotated and the app has not re-read it
(the app retries once with a fresh secret; repeated `password authentication failed` means the instance role lost
`secretsmanager:GetSecretValue`, or the Secrets Manager endpoint is unreachable); connection limit reached under load.

**Mitigate.** Database down: wait for `available` or restore (ADR 0002 has the RPO/RTO). Secret: check the role policy
and the `secretsmanager` endpoint security group. Connections: check `DatabaseConnections` against `max_connections`
for db.t3.micro, and scale the app tier in before the database.

## keystone-latency-p95

**Meaning.** p95 of target response time above 1 s for 3 minutes. Users notice slowness before errors.

**First look.** Dashboard `keystone`: is CPU on the app tier at the scaling target, and is desired capacity already at
the maximum? Then database CPU.

**Usual causes.** The tier is saturated and either scaling is still catching up (new instances take about 2 minutes to
serve) or the group is at `max_size`; slow queries (PostgreSQL logs statements over 500 ms).

**Mitigate.** At max: raise `asg_max` (and check the account's EC2 quota). Scaling too slow for the traffic shape: a
lower CPU target or a scheduled minimum before known peaks. Slow queries: find them in the PostgreSQL log, add the
index.

## keystone-db-cpu-80

**Meaning.** Database CPU above 80% for 5 minutes. On a burstable db.t3.micro this also spends CPU credits.

**First look.** `CPUUtilization`, `CPUCreditBalance` and `DatabaseConnections` for `keystone`; slow statements in the
PostgreSQL log.

**Mitigate.** Short term: scale the app tier in if it is generating the load. Fix: the query. If it is real load: a
larger class (one apply, a few minutes of downtime in single-AZ), or a read replica for read-heavy traffic.

## keystone-db-free-storage

**Meaning.** Less than 2 GiB free of the 20 GiB volume.

**Mitigate.** Increase `allocated_storage` (online for gp3; the next increase is only allowed 6 hours later), or set
`max_allocated_storage` to let RDS grow it. Then find what grew.
