"""Unit tests for Phase 9.5 natural-language operational intelligence router & guards."""

import json
from unittest.mock import MagicMock

import httpx
import pytest
from app.schemas.intelligence import IntelligenceAskRequest, IntelligenceRoutePlan
from app.services.intelligence_qa import (
    ROUTER_SYSTEM_PROMPT,
    OllamaOperationalRouter,
    OperationalIntelligenceQAService,
    OperationalLLMError,
)
from pydantic import ValidationError as PydanticValidationError


def _make_router(handler) -> OllamaOperationalRouter:
    return OllamaOperationalRouter(
        client=httpx.Client(transport=httpx.MockTransport(handler))
    )


class TestOllamaOperationalRouter:
    def test_rejects_non_localhost_url(self) -> None:
        with pytest.raises(ValueError, match="localhost"):
            OllamaOperationalRouter(base_url="http://external.example.com:11434")

    def test_valid_route_plan_parsed_and_sends_structured_schema(self) -> None:
        captured: dict = {}

        def _handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "operation": "most_used_resources",
                                "metric_basis": "bookings",
                                "days": 30,
                                "limit": 5,
                            }
                        )
                    }
                },
            )

        plan = _make_router(_handler).route_question("Most used machines this month?")
        assert captured["body"]["format"] == IntelligenceRoutePlan.model_json_schema()
        assert plan.operation == "most_used_resources"
        assert plan.metric_basis == "bookings"
        assert plan.days == 30
        assert plan.limit == 5

    def test_fabricated_operation_sql_injection_and_bad_bounds_fail_closed(self) -> None:
        bad_payloads = [
            {"most_used_resources": {"metric_basis": "bookings", "days": 30}},
            {"operation": "drop_all_tables"},
            {"operation": "requests_summary", "sql": "SELECT * FROM users;"},
            {"operation": "most_used_resources", "days": 9999},
            {"operation": "consumable_stock", "limit": 500},
            {"operation": "most_used_resources", "metric_basis": "runtime_hours"},
        ]
        for bad in bad_payloads:
            def _handler(request: httpx.Request, payload=bad) -> httpx.Response:
                return httpx.Response(
                    200, json={"message": {"content": json.dumps(payload)}}
                )

            plan = _make_router(_handler).route_question("malicious")
            assert plan.operation == "unsupported"

    def test_error_handling_matrix(self) -> None:
        def _timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timeout")

        with pytest.raises(OperationalLLMError, match="timed out"):
            _make_router(_timeout).route_question("q")

        def _connect(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        with pytest.raises(OperationalLLMError, match="unavailable"):
            _make_router(_connect).route_question("q")

        with pytest.raises(OperationalLLMError, match="not available"):
            _make_router(lambda r: httpx.Response(404)).route_question("q")

        with pytest.raises(OperationalLLMError, match="HTTP 502"):
            _make_router(lambda r: httpx.Response(502)).route_question("q")

        with pytest.raises(OperationalLLMError, match="invalid JSON"):
            _make_router(lambda r: httpx.Response(200, text="{bad")).route_question("q")

        with pytest.raises(OperationalLLMError, match="empty"):
            _make_router(
                lambda r: httpx.Response(200, json={"message": {"content": " "}})
            ).route_question("q")

        with pytest.raises(OperationalLLMError, match="structured JSON"):
            _make_router(
                lambda r: httpx.Response(200, json={"message": {"content": "SELECT 1;"}})
            ).route_question("q")

        with pytest.raises(OperationalLLMError, match="JSON object"):
            _make_router(
                lambda r: httpx.Response(200, json={"message": {"content": "[]"}})
            ).route_question("q")


class TestRouteAndAskSchemas:
    def test_strict_schema_validation(self) -> None:
        with pytest.raises(PydanticValidationError):
            IntelligenceAskRequest(question="")
        with pytest.raises(PydanticValidationError):
            IntelligenceRoutePlan(operation="requests_summary", extra_key="nope")  # type: ignore[call-arg]

    def test_unsupported_and_clarification_do_not_query_db(self) -> None:
        db = MagicMock()
        r_unsup = _make_router(
            lambda r: httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "operation": "unsupported",
                                "reason": "Physical runtime hours are not tracked.",
                            }
                        )
                    }
                },
            )
        )
        out1 = OperationalIntelligenceQAService.ask(
            db, question="How many hours was the laser running?", router_client=r_unsup
        )
        assert out1.status == "unsupported"
        assert out1.data is None
        db.execute.assert_not_called()

        r_clar = _make_router(
            lambda r: httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "operation": "clarification_needed",
                                "reason": "Do you mean bookings or take-away allocations?",
                            }
                        )
                    }
                },
            )
        )
        out2 = OperationalIntelligenceQAService.ask(
            db, question="Show me usage", router_client=r_clar
        )
        assert out2.status == "clarification_needed"
        assert out2.data is None
        db.execute.assert_not_called()

    def test_router_prompt_distinctions_and_no_placeholder_examples(self) -> None:
        assert "currently heavily allocated" in ROUTER_SYSTEM_PROMPT
        assert "resource_utilization" in ROUTER_SYSTEM_PROMPT
        assert "most_used_resources" in ROUTER_SYSTEM_PROMPT
        assert "ALWAYS unsupported (NEVER clarification_needed)" in ROUTER_SYSTEM_PROMPT
        assert "emails, phone numbers, contact details, credentials" in ROUTER_SYSTEM_PROMPT
        assert "Brief reason why unsupported." not in ROUTER_SYSTEM_PROMPT
        assert "Clarify which metric is requested." not in ROUTER_SYSTEM_PROMPT
