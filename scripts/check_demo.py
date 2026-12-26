"""Local smoke test and small latency sample. Does not submit feedback."""

import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx


def exercise(key):
    url = "http://127.0.0.1:8080"
    with httpx.Client(base_url=url, timeout=60, trust_env=False) as client:
        for path in ("/", "/about", "/healthz", "/readyz", "/metrics"):
            resp = client.get(path)
            print(path, resp.status_code, resp.json() if path == "/readyz" else "", flush=True)
            resp.raise_for_status()
        assert client.post("/v1/search", json={"query": "docker"}).status_code == 401
        client.headers["Authorization"] = "Bearer " + key
        for mode in ["bm25", "vector", "hybrid"]:
            response = client.post("/v1/search", json={"query": "docker", "mode": mode})
            response.raise_for_status()
            print(
                mode, response.headers.get("X-Degraded"), response.json()["timings_ms"], flush=True
            )
            assert response.json()["results"] and not response.headers.get("X-Degraded")

        def run(i):
            t = time.perf_counter()
            q = ["docker", "jenkins", "kubernetes", "ansible", "continuous integration"][i % 5]
            r = client.post("/v1/search", json={"query": q, "rerank": False})
            r.raise_for_status()
            assert not r.headers.get("X-Degraded")
            return time.perf_counter() - t, r.json()["cache"]

        with ThreadPoolExecutor(max_workers=3) as pool:
            samples = list(pool.map(run, range(50)))
        times = [round(t * 1000, 2) for t, _ in samples]
        q = statistics.quantiles(times, n=100, method="inclusive")
        print(
            "50 searches, cache hits",
            sum(y == "hit" for _, y in samples),
            "ms p50/p95/p99",
            *[round(q[i], 2) for i in (49, 94, 98)],
            flush=True,
        )
        for question in ["What is DevOps?", "How can I run Jenkins in Docker?"]:
            response = client.post("/v1/ask", json={"question": question, "stream": True})
            response.raise_for_status()
            assert "event: final" in response.text
            print(
                question,
                response.headers.get("X-Degraded"),
                "abstained",
                '"abstained": true' in response.text,
                flush=True,
            )
            assert not response.headers.get("X-Degraded")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("key", type=Path)
    exercise(parser.parse_args().key.read_text().strip())
