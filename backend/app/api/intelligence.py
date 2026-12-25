"""Read-only structured operational intelligence API endpoints (Phases 9.4–9.5)."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_csrf, require_permission
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.permissions import PERM_REPORTS_READ
from app.models.identity import User
from app.schemas.intelligence import (
    ConsumableDepletionResponse,
    ConsumableStockResponse,
    IntelligenceAskRequest,
    IntelligenceAskResponse,
    MostUsedResourcesResponse,
    RequestSummaryResponse,
    ResourceUtilizationResponse,
)
from app.services.errors import ValidationError
from app.services.intelligence_qa import (
    OllamaOperationalRouter,
    OperationalIntelligenceQAService,
    OperationalLLMError,
)
from app.services.operational_intelligence import OperationalIntelligenceService

router = APIRouter(prefix="/intelligence", tags=["intelligence"])


def get_operational_router_client(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> OllamaOperationalRouter:
    """Return local Ollama router client for Phase 9.5 natural-language analytics."""
    return OllamaOperationalRouter(
        base_url=settings.ollama_base_url,
        model=settings.ollama_gen_model,
        timeout_seconds=settings.ollama_gen_timeout_seconds,
    )


@router.get(
    "/most-used-resources",
    response_model=MostUsedResourcesResponse,
    status_code=status.HTTP_200_OK,
    summary="Rank active resources by booking count or allocated quantity over a date range",
)
def get_most_used_resources(
    metric_basis: Literal["bookings", "allocations"] = Query(default="bookings"),
    start_date: datetime | None = Query(default=None),  # noqa: B008
    end_date: datetime | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=10, ge=1, le=50),
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MostUsedResourcesResponse:
    try:
        res = OperationalIntelligenceService.get_most_used_resources(
            db,
            metric_basis=metric_basis,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    return res


@router.get(
    "/consumables/stock",
    response_model=ConsumableStockResponse,
    status_code=status.HTTP_200_OK,
    summary="Paginated consumable stock levels and low-stock indicators",
)
def get_consumable_stock(
    low_stock_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ConsumableStockResponse:
    res = OperationalIntelligenceService.get_consumable_stock(
        db,
        low_stock_only=low_stock_only,
        limit=limit,
        offset=offset,
    )
    db.commit()
    return res


@router.get(
    "/consumables/depletion",
    response_model=ConsumableDepletionResponse,
    status_code=status.HTTP_200_OK,
    summary="Consumable depletion rates from the append-only inventory movement ledger",
)
def get_consumable_depletion(
    start_date: datetime | None = Query(default=None),  # noqa: B008
    end_date: datetime | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=10, ge=1, le=50),
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ConsumableDepletionResponse:
    try:
        res = OperationalIntelligenceService.get_consumable_depletion(
            db,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    return res


@router.get(
    "/utilization",
    response_model=ResourceUtilizationResponse,
    status_code=status.HTTP_200_OK,
    summary="Resource allocation, reservation, availability, and asset-status summary",
)
def get_resource_utilization(
    resource_type: Literal["asset", "reusable_tool", "consumable"] | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ResourceUtilizationResponse:
    res = OperationalIntelligenceService.get_resource_utilization(
        db,
        resource_type=resource_type,
        limit=limit,
        offset=offset,
    )
    db.commit()
    return res


@router.get(
    "/requests/summary",
    response_model=RequestSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Pending approval counts and request status breakdown",
)
def get_requests_summary(
    start_date: datetime | None = Query(default=None),  # noqa: B008
    end_date: datetime | None = Query(default=None),  # noqa: B008
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RequestSummaryResponse:
    try:
        res = OperationalIntelligenceService.get_requests_summary(
            db,
            start_date=start_date,
            end_date=end_date,
        )
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    db.commit()
    return res


@router.post(
    "/ask",
    response_model=IntelligenceAskResponse,
    status_code=status.HTTP_200_OK,
    summary="Answer a natural-language operational question via allowlisted analytics",
)
def ask_operational_intelligence(
    payload: IntelligenceAskRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    _user: User = Depends(require_permission(PERM_REPORTS_READ)),  # noqa: B008
    router_client: OllamaOperationalRouter = Depends(get_operational_router_client),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> IntelligenceAskResponse:
    try:
        res = OperationalIntelligenceQAService.ask(
            db,
            question=payload.question,
            router_client=router_client,
        )
    except OperationalLLMError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    db.commit()
    return res
