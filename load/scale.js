// Scaling drill: a fixed arrival rate of CPU-bound requests through the load balancer.
// RATE requests per second of /work?ms=WORK_MS for DURATION. The workflow stops k6 early once the
// Auto Scaling group has scaled out, so DURATION is only an upper bound.
import http from "k6/http";
import { check } from "k6";

const base = `http://${__ENV.ALB_DNS}`;

export const options = {
  scenarios: {
    cpu: {
      executor: "constant-arrival-rate",
      rate: Number(__ENV.RATE || 8),
      timeUnit: "1s",
      duration: __ENV.DURATION || "10m",
      preAllocatedVUs: 40,
      maxVUs: 120,
    },
  },
  summaryTrendStats: ["avg", "p(50)", "p(95)", "max"],
};

export default function () {
  const res = http.get(`${base}/work?ms=${__ENV.WORK_MS || 300}`, { timeout: "10s" });
  check(res, { "status 200": (r) => r.status === 200 });
}
