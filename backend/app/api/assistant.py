"""Unified AI assistant backend API endpoint (Phase 9.6)."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_csrf
from app.api.documents import get_embedding_client, get_generation_client, get_vector_store
from app.api.intelligence import get_operational_router_client
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models.identity import User
from app.rag.embeddings import EmbeddingServiceError, OllamaEmbeddingClient
from app.rag.generation import GenerationServiceError, OllamaGenerationClient
from app.rag.vector_store import FaissVectorStore, VectorStoreError
from app.schemas.assistant import AssistantAskRequest, AssistantAskResponse
from app.services.assistant import (
    AssistantPermissionError,
    AssistantRouterError,
    OllamaAssistantRouter,
    UnifiedAssistantService,
)
from app.services.auth import AuthService
from app.services.intelligence_qa import OllamaOperationalRouter, OperationalLLMError

router = APIRouter(prefix="/assistant", tags=["assistant"])


def get_assistant_router_client(
    settings: Settings = Depends(get_settings),  # noqa: B008
) -> OllamaAssistantRouter:
    """Return local Ollama top-level intent router client."""
    return OllamaAssistantRouter(
        base_url=settings.ollama_base_url,
        model=settings.ollama_gen_model,
        timeout_seconds=settings.ollama_gen_timeout_seconds,
    )


@router.post(
    "/ask",
    response_model=AssistantAskResponse,
    status_code=status.HTTP_200_OK,
    summary="Unified AI assistant routing strictly to RAG or operational intelligence",
)
def ask_assistant(
    payload: AssistantAskRequest,
    _csrf: None = Depends(require_csrf),  # noqa: B008
    user: User = Depends(get_current_user),  # noqa: B008
    assistant_router: OllamaAssistantRouter = Depends(get_assistant_router_client),  # noqa: B008
    embedder: OllamaEmbeddingClient = Depends(get_embedding_client),  # noqa: B008
    store: FaissVectorStore = Depends(get_vector_store),  # noqa: B008
    generator: OllamaGenerationClient = Depends(get_generation_client),  # noqa: B008
    operational_router: OllamaOperationalRouter = Depends(  # noqa: B008
        get_operational_router_client
    ),
    settings: Settings = Depends(get_settings),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AssistantAskResponse:
    _roles, permissions = AuthService.get_user_roles_and_permissions(db, user_id=user.id)
    effective_top_k = payload.top_k if payload.top_k is not None else settings.rag_qa_top_k
    try:
        res = UnifiedAssistantService.ask(
            db,
            question=payload.question,
            user_permissions=permissions,
            assistant_router=assistant_router,
            embedder=embedder,
            store=store,
            generator=generator,
            operational_router=operational_router,
            top_k=effective_top_k,
            max_context_chars=settings.rag_qa_max_context_chars,
            min_score=settings.rag_qa_min_score,
            category=payload.category,
        )
    except AssistantPermissionError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except (
        AssistantRouterError,
        EmbeddingServiceError,
        VectorStoreError,
        GenerationServiceError,
        OperationalLLMError,
    ) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    db.commit()
    return res
