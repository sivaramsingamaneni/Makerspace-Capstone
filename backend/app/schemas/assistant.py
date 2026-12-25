"""Pydantic schemas for the unified AI assistant endpoint (Phase 9.6)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.documents import DocumentCitationResponse
from app.schemas.intelligence import DateRangeWindow

AssistantRoute = Literal[
    "documents_rag",
    "operational_intelligence",
    "clarification_needed",
    "unsupported",
]


class AssistantRoutePlan(BaseModel):
    """Strict allowlist schema for top-level intent classification (no extras, no SQL)."""

    model_config = ConfigDict(extra="forbid")

    route: AssistantRoute
    reason: str | None = Field(default=None, max_length=300)


class AssistantAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    top_k: int | None = Field(default=None, ge=1, le=10)
    category: str | None = Field(default=None, max_length=50)


class AssistantAskResponse(BaseModel):
    question: str
    source: Literal["documents_rag", "operational_intelligence", "none"]
    status: Literal["answered", "abstained", "clarification_needed", "unsupported"]
    answer: str
    citations: list[DocumentCitationResponse] = Field(default_factory=list)
    operation: str | None = None
    data: dict[str, Any] | None = None
    metric_definition: str | None = None
    date_range: DateRangeWindow | None = None
    limitations: list[str] = Field(default_factory=list)
    generated_at: datetime
    model: str
