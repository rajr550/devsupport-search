"""Verify excerpt provenance on local questions. Relevance requires human judgments."""

import argparse
import json
import time
from pathlib import Path

import httpx


def check(payload):
    if payload["abstained"]:
        assert not payload["citations"]
        return "abstained"
    (citation,) = payload["citations"]
    assert citation["n"] == 1 and citation["license_url"]
    assert payload["answer"].endswith(" [1]")
    text = payload["answer"][:-4].strip()
    source = next(r for r in payload["results"] if r["label"] == citation["label"])
    assert text and text in source["snippet"] and source["url"] == citation["url"]
    return "verified"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("key", type=Path)
    parser.add_argument(
        "questions",
        nargs="*",
        default=[
            "What is DevOps?",
            "How can I run Jenkins in Docker?",
            "How do I manage configuration using Ansible?",
            "What is the capital of Neptune's smallest moon?",
        ],
    )
    args = parser.parse_args()
    auth = {"Authorization": "Bearer " + args.key.read_text().strip()}
    with httpx.Client(
        base_url="http://127.0.0.1:8080", headers=auth, timeout=60, trust_env=False
    ) as c:
        for index, q in enumerate(args.questions):
            t = time.perf_counter()
            response = c.post("/v1/ask", json={"question": q})
            response.raise_for_status()
            data = response.json()
            print(
                json.dumps(
                    {
                        "index": index,
                        "status": check(data),
                        "seconds": round(time.perf_counter() - t, 2),
                        "degraded": response.headers.get("X-Degraded"),
                        "url": next((s["url"] for s in data["citations"]), None),
                        "usage": data["usage"],
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
