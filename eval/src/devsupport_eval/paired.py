"""Compare two evaluation outputs on exactly the same queries."""

import json
import sys
from pathlib import Path

from devsupport_eval.metrics import bootstrap_ci


def compare(reference, candidate, metric="ndcg@10"):
    if not reference or reference.keys() != candidate.keys():
        raise ValueError("Paired runs require the same nonempty query set")
    differences = [candidate[k][metric] - reference[k][metric] for k in sorted(reference)]
    return {
        "count": len(differences),
        "delta": sum(differences) / len(differences),
        "ci95": bootstrap_ci(differences),
    }


if __name__ == "__main__":
    a, b = (json.loads(Path(p).read_text(encoding="utf8"))["per_query"] for p in sys.argv[1:])
    print(compare(a, b))
