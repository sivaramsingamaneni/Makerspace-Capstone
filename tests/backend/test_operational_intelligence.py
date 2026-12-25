"""Unit tests for Phase 9.4 operational intelligence window validation and empty states."""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
from app.services.errors import ValidationError
from app.services.operational_intelligence import (
    MAX_WINDOW_DAYS,
    OperationalIntelligenceService,
    resolve_date_window,
)


class TestDateWindowValidation:
    def test_defaults_to_30_days_utc(self) -> None:
        now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
        w = resolve_date_window(None, None, now=now)
        assert w.end_date == now
        assert w.start_date == now - timedelta(days=30)
        assert w.window_days == 30.0

    def test_normalizes_naive_timestamps_as_utc(self) -> None:
        s = datetime(2026, 5, 1, 0, 0)
        e = datetime(2026, 5, 11, 0, 0)
        w = resolve_date_window(s, e)
        assert w.start_date.tzinfo == UTC
        assert w.end_date.tzinfo == UTC
        assert w.window_days == 10.0

    def test_rejects_inverted_and_oversized_windows(self) -> None:
        base = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
        with pytest.raises(ValidationError, match="later than"):
            resolve_date_window(base, base)
        with pytest.raises(ValidationError, match="later than"):
            resolve_date_window(base + timedelta(days=1), base)
        with pytest.raises(ValidationError, match=str(MAX_WINDOW_DAYS)):
            resolve_date_window(base, base + timedelta(days=MAX_WINDOW_DAYS + 1))


class TestEmptyDataHonesty:
    def test_empty_most_used_bookings_and_allocations(self) -> None:
        db = MagicMock()
        db.execute.return_value.all.return_value = []

        r_book = OperationalIntelligenceService.get_most_used_resources(
            db, metric_basis="bookings"
        )
        assert r_book.insufficient_data is True
        assert r_book.items == []
        assert "NOT physical machine runtime" in r_book.metric_definition

        r_alloc = OperationalIntelligenceService.get_most_used_resources(
            db, metric_basis="allocations"
        )
        assert r_alloc.insufficient_data is True
        assert r_alloc.items == []

    def test_empty_depletion_reports_insufficient_data(self) -> None:
        db = MagicMock()
        db.execute.return_value.all.return_value = []
        res = OperationalIntelligenceService.get_consumable_depletion(db)
        assert res.insufficient_data is True
        assert res.items == []

    def test_zero_on_hand_utilization_returns_none_ratio(self) -> None:
        fake_res = MagicMock()
        fake_res.id = "00000000-0000-0000-0000-000000000001"
        fake_res.sku = "SKU-ZERO"
        fake_res.name = "Empty Tool"
        fake_res.resource_type = "reusable_tool"
        fake_res.usage_mode = "take_away"
        fake_res.unit_of_measure = "unit"
        fake_res.on_hand_qty = 0
        fake_res.reserved_qty = 0
        fake_res.allocated_qty = 0
        fake_res.unavailable_qty = 0

        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(scalar_one=lambda: 1),
            MagicMock(scalars=lambda: MagicMock(all=lambda: [fake_res])),
            MagicMock(all=list),
            MagicMock(all=list),
        ]
        res = OperationalIntelligenceService.get_resource_utilization(db)
        assert res.total == 1
        assert res.items[0].utilization_ratio is None
        assert res.items[0].active_allocation_count == 0
        assert res.items[0].asset_status_counts == {}

    def test_empty_requests_summary(self) -> None:
        db = MagicMock()
        db.execute.side_effect = [
            MagicMock(all=list),
            MagicMock(scalar_one_or_none=lambda: None),
        ]
        res = OperationalIntelligenceService.get_requests_summary(db)
        assert res.total_requests == 0
        assert res.pending_approval_count == 0
        assert res.active_fulfillment_count == 0
        assert res.oldest_pending_submitted_at is None
        assert res.by_status == {}
