"""Event stream envelope definitions (schema_version 1)."""

from datetime import datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import BaseModel, model_validator

EventType = Literal["post.created", "post.edited", "post.deleted"]


class EventEnvelope(BaseModel):
    """Canonical event envelope published to Redpanda topics."""

    schema_version: Literal[1] = 1
    event_id: UUID
    type: EventType
    site: str
    post_id: int
    version: int
    event_time: datetime
    synthetic: bool = False
    payload: dict[str, Any] | None = None

    @property
    def partition_key(self) -> str:
        """Return the Kafka/Redpanda partition key preserving per-post ordering."""
        return f"{self.site}:{self.post_id}"

    @model_validator(mode="after")
    def _validate_payload_for_event_type(self) -> Self:
        if self.type == "post.deleted" and self.payload is not None:
            raise ValueError("post.deleted events must not include a payload")
        if self.type != "post.deleted" and self.payload is None:
            raise ValueError(f"{self.type} events require a payload")
        return self
