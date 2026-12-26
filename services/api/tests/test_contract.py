"""Verify stable parts of the OpenAPI request contract across package versions."""

import json
from pathlib import Path

from devsupport_api.main import app

SNAPSHOT = Path(__file__).with_name("openapi-requests.json")


def contract():
    schema = app.openapi()
    return {
        (route if method == "post" else f"{method.upper()} {route}"): {
            "request": operation["requestBody"]["content"]["application/json"]["schema"],
            "statuses": sorted(operation["responses"]),
        }
        for route, op in schema["paths"].items()
        if route.startswith("/v1/")
        for method, operation in op.items()
    } | {
        "models": {
            name: {
                "required": sorted(model.get("required", [])),
                "fields": sorted(model["properties"]),
            }
            for name, model in schema["components"]["schemas"].items()
            if name in {"Search", "Ask", "Chat", "Feedback", "Filters"}
        }
    }


def test_request_contract():
    assert contract() == json.loads(SNAPSHOT.read_text())


if __name__ == "__main__":
    SNAPSHOT.write_text(json.dumps(contract(), indent=2, sort_keys=True) + "\n", encoding="utf8")
