"""Repeatable local excerpt review. Read each reply against its rubric before scoring it."""

import argparse
from pathlib import Path
from uuid import uuid4

import httpx
from answer_eval import check

# Each tuple starts a fresh conversation. Keep the rubric independent of retrieved text.
CASES = [
    [
        ("How can I find files owned by a particular user in Linux?", "find with -user and a path"),
        (
            "What if I only want files larger than 100 MB?",
            "keep owner, add correct threshold or flag any mismatch",
        ),
        ("Does that include subdirectories?", "explain recursive traversal under the start path"),
    ],
    [
        ("How do I redirect stderr to a file in Bash?", "use 2> or 2>> and identify stderr"),
        ("And stdout too?", "route both streams to the same file, observing redirection order"),
    ],
    [
        ("How do I list hidden files with ls in Linux?", "ls -a or -A"),
        (
            "How do I configure Jenkins to run in Docker?",
            "switch topic and provide a relevant Jenkins setup step",
        ),
    ],
    [
        (
            "How do I use arrays in strictly POSIX sh without Bash?",
            "identify lack of native arrays or give a portable substitute",
        ),
    ],
    [
        ("Can you explain that?", "ask for a topic or abstain without invented context"),
    ],
    [
        ("What is the capital of Neptune's smallest moon?", "abstain"),
    ],
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("key", type=Path)
    args = parser.parse_args()
    auth = {"Authorization": "Bearer " + args.key.read_text().strip()}
    with httpx.Client(
        base_url="http://127.0.0.1:8080", headers=auth, timeout=60, trust_env=False
    ) as client:
        print("Index", client.get("/readyz").raise_for_status().json())
        for i, case in enumerate(CASES, 1):
            thread = {"conversation_id": str(uuid4())}
            previous = None
            try:
                for j, (question, rubric) in enumerate(case, 1):
                    body = {
                        **thread,
                        "question": question,
                        "use_ai": False,
                        "previous_turn": previous,
                    }
                    response = client.post("/v1/ask", json=body).raise_for_status()
                    data = response.json()
                    previous = data["query_id"]
                    if response.headers.get("X-Degraded") or any(data["usage"].values()):
                        raise ValueError("Expected a healthy, local-only reply")
                    print(i, j, question, check(data), data["context_status"], flush=True)
                    print("Rubric", rubric)
                    print("Answer", data["answer"], data.get("example_notice") or "")
                    for ref in data["citations"]:
                        print(ref["url"], ref.get("owner_display_name"), ref["license_url"])
            finally:
                client.request("DELETE", "/v1/ask", json=thread).raise_for_status()


if __name__ == "__main__":
    main()
