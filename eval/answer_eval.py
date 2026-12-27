"""Check cited passages and links. Relevance and factuality require human judgments."""

import argparse
import json
import re
import time
from pathlib import Path

import httpx


def check(payload):
    if payload["abstained"]:
        assert not payload["citations"]
        return "abstained"
    assert payload["citations"]
    generated = payload["answer_type"] == "generated"
    if generated:
        prose = re.sub(r"```.*?```", "", payload["answer"], flags=re.S)
        assert set(map(int, re.findall(r"\[(\d+)\]", prose))) == set(
            range(1, len(payload["citations"]) + 1)
        )
    else:
        assert len(payload["citations"]) == 1
    for n, citation in enumerate(payload["citations"], 1):
        assert citation["n"] == n and citation["license_url"]
        text = citation["evidence"]
        source = next(r for r in payload["results"] if r["label"] == citation["label"])
        assert text and text in source["snippet"] and source["url"] == citation["url"]
        assert source["license_url"] == citation["license_url"]
        if generated:
            assert citation["quotes"] and all(q and q in text for q in citation["quotes"])
        else:
            assert payload["answer"] == text + "\n\n[1]"
    return "citations_verified"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("key", type=Path)
    parser.add_argument(
        "--use-ai", action="store_true", help="Allow provider requests that can use Groq quota."
    )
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
            response = c.post("/v1/ask", json={"question": q, "use_ai": args.use_ai})
            response.raise_for_status()
            data = response.json()
            if not args.use_ai and (
                data["answer_type"] == "generated"
                or any(data["usage"].get(field) for field in ("input_tokens", "output_tokens"))
            ):
                raise ValueError("Unexpected generation in local-only mode")
            print(
                json.dumps(
                    {
                        "index": index,
                        "status": check(data),
                        "mode": data["answer_type"],
                        "generation": data["generation_status"],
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
