"""Smoke tests for the DevSupport Search API service."""

import unittest

from fastapi.testclient import TestClient

from devsupport_api.main import create_app


class HealthEndpointTests(unittest.TestCase):
    """Verify baseline liveness endpoint behavior."""

    def test_healthz_returns_ok(self) -> None:
        client = TestClient(create_app())
        response = client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


if __name__ == "__main__":
    unittest.main()
