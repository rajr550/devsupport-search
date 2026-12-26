// Run only on the internal Docker network with a dedicated local key.
import http from "k6/http";
import { check } from "k6";

const token = open("/run/secrets/demo.key").trim();
const queries = [
  "Docker networking",
  "Ansible configuration",
  "continuous integration",
  "Jenkins",
  "Kubernetes",
];
export const options = {
  scenarios: {
    search: {
      executor: "constant-arrival-rate",
      rate: 2,
      timeUnit: "1s",
      duration: "15s",
      preAllocatedVUs: 3,
      maxVUs: 6,
    },
  },
  thresholds: {
    checks: ["rate==1"],
    http_req_failed: ["rate==0"],
    dropped_iterations: ["count==0"],
    http_req_duration: ["p(95)<300"],
  },
};
export default function () {
  const response = http.post(
    "http://api:8000/v1/search",
    JSON.stringify({ query: queries[(__VU + __ITER) % queries.length], rerank: false }),
    {
      headers: {
        Authorization: "Bearer " + token,
        "Content-Type": "application/json",
      },
    }
  );
  check(response, {
    "healthy search": (r) =>
      r.status === 200 && !r.headers["X-Degraded"] && r.json("results").length > 0,
  });
}
