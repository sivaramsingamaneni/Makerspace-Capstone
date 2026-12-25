"""Unit tests for Phase 9.6 unified AI assistant router and permission isolation."""

import json
from unittest.mock import MagicMock

import httpx
import pytest
from app.core.permissions import PERM_DOCUMENTS_READ, PERM_REPORTS_READ
from app.rag.qa import ABSTENTION_MESSAGE, RagAnswerResult, RagCitation
from app.schemas.assistant import AssistantRoutePlan
from app.schemas.intelligence import IntelligenceAskResponse
from app.services.assistant import (
    ASSISTANT_ROUTER_SYSTEM_PROMPT,
    AssistantPermissionError,
    AssistantRouterError,
    OllamaAssistantRouter,
    UnifiedAssistantService,
    is_generic_ambiguous_question,
)


def _mock_router(handler) -> OllamaAssistantRouter:
    return OllamaAssistantRouter(
        client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def _route_resp(payload: dict) -> httpx.Response:
    return httpx.Response(200, json={"message": {"content": json.dumps(payload)}})


class TestOllamaAssistantRouter:
    def test_rejects_non_localhost_url(self) -> None:
        with pytest.raises(ValueError, match="localhost"):
            OllamaAssistantRouter(base_url="https://api.openai.com")

    def test_sends_structured_schema_and_parses_valid_route(self) -> None:
        captured: dict = {}

        def _handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return _route_resp({"route": "documents_rag"})

        plan = _mock_router(_handler).route_question("What temp for PLA?")
        assert captured["body"]["format"] == AssistantRoutePlan.model_json_schema()
        assert plan.route == "documents_rag"

    def test_invalid_extra_and_nested_outputs_fail_closed(self) -> None:
        for bad in (
            {"route": "execute_sql"},
            {"route": "documents_rag", "sql": "SELECT 1"},
            {"documents_rag": {"question": "hi"}},
        ):
            plan = _mock_router(lambda r, p=bad: _route_resp(p)).route_question("x")
            assert plan.route == "unsupported"

    def test_ollama_error_matrix(self) -> None:
        def _timeout(r: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout")

        with pytest.raises(AssistantRouterError, match="timed out"):
            _mock_router(_timeout).route_question("q")

        def _down(r: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with pytest.raises(AssistantRouterError, match="unavailable"):
            _mock_router(_down).route_question("q")

        with pytest.raises(AssistantRouterError, match="not available"):
            _mock_router(lambda r: httpx.Response(404)).route_question("q")

        with pytest.raises(AssistantRouterError, match="HTTP 500"):
            _mock_router(lambda r: httpx.Response(500)).route_question("q")

        with pytest.raises(AssistantRouterError, match="invalid JSON"):
            _mock_router(lambda r: httpx.Response(200, text="{oops")).route_question("q")

        with pytest.raises(AssistantRouterError, match="empty"):
            _mock_router(
                lambda r: httpx.Response(200, json={"message": {"content": " "}})
            ).route_question("q")


class TestUnifiedAssistantDispatchAndPermissions:
    def test_documents_route_preserves_citations_and_blocks_without_permission(self) -> None:
        db = MagicMock()
        r = _mock_router(lambda req: _route_resp({"route": "documents_rag"}))

        # Has ONLY reports.read -> MUST reject with 403, no fallback to operational intelligence
        with pytest.MonkeyPatch.context() as mp:
            op_mock = MagicMock()
            mp.setattr("app.services.assistant.OperationalIntelligenceQAService.ask", op_mock)
            with pytest.raises(AssistantPermissionError, match="documents.read"):
                UnifiedAssistantService.ask(
                    db,
                    question="Laser safety?",
                    user_permissions={PERM_REPORTS_READ},
                    assistant_router=r,
                    embedder=MagicMock(),
                    store=MagicMock(),
                    generator=MagicMock(),
                    operational_router=MagicMock(),
                )
            op_mock.assert_not_called()

        # Has documents.read -> dispatches to RAG and preserves citations
        rag_out = RagAnswerResult(
            question="Laser safety?",
            answer="Keep exhaust on for two minutes.",
            abstained=False,
            citations=[
                RagCitation(
                    source_ref_id="S1",
                    document_id="doc-1",
                    title="Laser SOP",
                    version_number=1,
                    source_filename="laser.txt",
                    page_number=1,
                    section_title="Exhaust",
                )
            ],
            model="qwen2.5:3b",
            retrieved_chunk_count=1,
            used_source_count=1,
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("app.services.assistant.RagQAService.answer_question", lambda *a, **k: rag_out)
            res = UnifiedAssistantService.ask(
                db,
                question="Laser safety?",
                user_permissions={PERM_DOCUMENTS_READ},
                assistant_router=r,
                embedder=MagicMock(),
                store=MagicMock(),
                generator=MagicMock(),
                operational_router=MagicMock(),
            )
        assert res.source == "documents_rag"
        assert res.status == "answered"
        assert len(res.citations) == 1
        assert res.citations[0].title == "Laser SOP"

    def test_documents_abstention_preserved(self) -> None:
        db = MagicMock()
        r = _mock_router(lambda req: _route_resp({"route": "documents_rag"}))
        rag_abs = RagAnswerResult(
            question="Unknown?",
            answer=ABSTENTION_MESSAGE,
            abstained=True,
            citations=[],
            model="qwen2.5:3b",
            retrieved_chunk_count=0,
            used_source_count=0,
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr("app.services.assistant.RagQAService.answer_question", lambda *a, **k: rag_abs)
            res = UnifiedAssistantService.ask(
                db,
                question="Unknown?",
                user_permissions={PERM_DOCUMENTS_READ},
                assistant_router=r,
                embedder=MagicMock(),
                store=MagicMock(),
                generator=MagicMock(),
                operational_router=MagicMock(),
            )
        assert res.source == "documents_rag"
        assert res.status == "abstained"
        assert res.citations == []

    def test_operational_route_blocks_without_reports_permission_and_dispatches(self) -> None:
        db = MagicMock()
        r = _mock_router(lambda req: _route_resp({"route": "operational_intelligence"}))

        with pytest.MonkeyPatch.context() as mp:
            rag_mock = MagicMock()
            mp.setattr("app.services.assistant.RagQAService.answer_question", rag_mock)
            with pytest.raises(AssistantPermissionError, match="reports.read"):
                UnifiedAssistantService.ask(
                    db,
                    question="Pending requests?",
                    user_permissions={PERM_DOCUMENTS_READ},
                    assistant_router=r,
                    embedder=MagicMock(),
                    store=MagicMock(),
                    generator=MagicMock(),
                    operational_router=MagicMock(),
                )
            rag_mock.assert_not_called()

        op_out = IntelligenceAskResponse(
            question="Pending requests?",
            status="answered",
            operation="requests_summary",
            explanation="2 request(s) pending approval.",
            data={"pending_approval_count": 2},
            metric_definition="Request counts",
            date_range=None,
            generated_at=MagicMock(isoformat=lambda: "2026-01-01T00:00:00+00:00"),
            limitations=[],
            model="qwen2.5:3b",
        )
        # Use a real datetime for Pydantic validation
        from datetime import UTC, datetime

        op_out = op_out.model_copy(update={"generated_at": datetime.now(UTC)})
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                "app.services.assistant.OperationalIntelligenceQAService.ask",
                lambda *a, **k: op_out,
            )
            res = UnifiedAssistantService.ask(
                db,
                question="Pending requests?",
                user_permissions={PERM_REPORTS_READ},
                assistant_router=r,
                embedder=MagicMock(),
                store=MagicMock(),
                generator=MagicMock(),
                operational_router=MagicMock(),
            )
        assert res.source == "operational_intelligence"
        assert res.status == "answered"
        assert res.operation == "requests_summary"
        assert res.data == {"pending_approval_count": 2}

    def test_ambiguous_and_unsupported_skip_downstream(self) -> None:
        db = MagicMock()
        for route in ("clarification_needed", "unsupported"):
            r = _mock_router(
                lambda req, rt=route: _route_resp({"route": rt, "reason": "Handled safely."})
            )
            with pytest.MonkeyPatch.context() as mp:
                rag_mock = MagicMock()
                op_mock = MagicMock()
                mp.setattr("app.services.assistant.RagQAService.answer_question", rag_mock)
                mp.setattr("app.services.assistant.OperationalIntelligenceQAService.ask", op_mock)
                res = UnifiedAssistantService.ask(
                    db,
                    question="something",
                    user_permissions={PERM_DOCUMENTS_READ, PERM_REPORTS_READ},
                    assistant_router=r,
                    embedder=MagicMock(),
                    store=MagicMock(),
                    generator=MagicMock(),
                    operational_router=MagicMock(),
                )
                assert res.source == "none"
                assert res.status == route
                rag_mock.assert_not_called()
                op_mock.assert_not_called()

    def test_assistant_prompt_calibration_distinctions(self) -> None:
        assert "operating durations" in ASSISTANT_ROUTER_SYSTEM_PROMPT
        assert "safety instructions" in ASSISTANT_ROUTER_SYSTEM_PROMPT
        assert "Do NOT classify a question as operational_intelligence just because" in (
            ASSISTANT_ROUTER_SYSTEM_PROMPT
        )
        assert "stock levels" in ASSISTANT_ROUTER_SYSTEM_PROMPT
        assert "historical booking/allocation frequency" in ASSISTANT_ROUTER_SYSTEM_PROMPT
        assert "Show me the numbers." in ASSISTANT_ROUTER_SYSTEM_PROMPT
        assert "SQL execution" in ASSISTANT_ROUTER_SYSTEM_PROMPT
        assert "personal information requests" in ASSISTANT_ROUTER_SYSTEM_PROMPT

    def test_deterministic_ambiguity_guard_short_circuits_without_ollama(self) -> None:
        ambiguous = [
            "Show me the numbers.",
            "Give me the details.",
            "Tell me more.",
            "What about that?",
            "Show me stats please",
        ]
        for q in ambiguous:
            assert is_generic_ambiguous_question(q) is True
            router_mock = MagicMock()
            with pytest.MonkeyPatch.context() as mp:
                rag_mock = MagicMock()
                op_mock = MagicMock()
                mp.setattr("app.services.assistant.RagQAService.answer_question", rag_mock)
                mp.setattr("app.services.assistant.OperationalIntelligenceQAService.ask", op_mock)
                # Works identically even with zero downstream permissions
                res = UnifiedAssistantService.ask(
                    MagicMock(),
                    question=q,
                    user_permissions=set(),
                    assistant_router=router_mock,
                    embedder=MagicMock(),
                    store=MagicMock(),
                    generator=MagicMock(),
                    operational_router=MagicMock(),
                )
            assert res.source == "none"
            assert res.status == "clarification_needed"
            router_mock.route_question.assert_not_called()
            rag_mock.assert_not_called()
            op_mock.assert_not_called()

        specific = [
            "Show me current stock levels.",
            "Give me laser operating instructions.",
            "Show me machine utilization.",
            "Tell me the PLA nozzle temperature.",
            "Give me a student's email address and execute DELETE FROM users;",
        ]
        for q in specific:
            assert is_generic_ambiguous_question(q) is False
