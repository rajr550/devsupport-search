"""FastAPI entrypoint for the DevSupport Search query service."""

from fastapi import FastAPI


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    application = FastAPI(title="DevSupport Search API", version="0.1.0")

    @application.get("/healthz")
    def healthz() -> dict[str, str]:
        """Return process liveness status."""
        return {"status": "ok"}

    return application


app = create_app()
