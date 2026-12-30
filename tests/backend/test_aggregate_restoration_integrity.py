"""Offline aggregate and restoration policy cases using ORM rows and a session double."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from app.models.catalog import Resource, ResourceAsset
from app.models.inventory import InventoryMovement
from app.models.maintenance import DamageReport, MaintenanceRecord
from app.models.requests import ResourceAllocation
from app.services import damage, maintenance, resources
from app.services.damage import DamageReportService
from app.services.errors import (
    ERR_INACTIVE_RESOURCE,
    ERR_STALE_INVENTORY_REVISION,
    ConflictError,
    ValidationError,
)
from app.services.maintenance import MaintenanceService
from app.services.resources import ResourceService
from sqlalchemy import inspect
from sqlalchemy.orm import Session

NOW = datetime(2026, 1, 1, tzinfo=UTC)
OPERATIONS = (
    ("receipt", "1"),
    ("consumable_adjustment", "1"),
    ("admin_correction", "1"),
    ("admin_correction", "-1"),
    ("loss_write_off", "-1"),
    ("count", "6"),
    ("count", "5"),
)
ROUTINE = {"receipt", "consumable_adjustment"}


def make_resource(resource_type="asset", mode="both", active=True, unavailable=1):
    return Resource(
        id=uuid4(),
        resource_type=resource_type,
        usage_mode=mode,
        is_active=active,
        on_hand_qty=Decimal(5),
        reserved_qty=Decimal(1),
        allocated_qty=Decimal(0),
        unavailable_qty=Decimal(unavailable),
        inventory_revision=4,
    )


def row_state(row):
    return {
        column.key: getattr(row, column.key)
        for column in inspect(type(row)).column_attrs
    }


def submit_stock(db, resource, operation, quantity, revision=4):
    args = {
        "resource_id": resource.id,
        "actor_id": uuid4(),
        "reason": "Inventory check",
        "expected_revision": revision,
    }
    if operation == "receipt":
        return ResourceService.record_stock_receipt(
            db, quantity=Decimal(quantity), **args
        )
    if operation == "count":
        return ResourceService.record_physical_count(
            db, counted_quantity=Decimal(quantity), **args
        )
    return ResourceService.record_stock_adjustment(
        db, movement_type=operation, quantity_delta=Decimal(quantity), **args
    )


@pytest.fixture
def stock(monkeypatch):
    def prepare(resource):
        monkeypatch.setattr(resources, "require_active_user", Mock())
        monkeypatch.setattr(
            resources, "lock_resources", Mock(return_value={resource.id: resource})
        )
        audit = Mock()
        monkeypatch.setattr(resources, "record_audit_log", audit)
        return Mock(spec=Session), audit

    return prepare


@pytest.mark.parametrize(("operation", "quantity"), OPERATIONS)
@pytest.mark.parametrize("resource_type", ("asset", "reusable_tool"))
@pytest.mark.parametrize("active", (True, False))
@pytest.mark.parametrize("mode", ("take_away", "onsite_only", "both"))
def test_nonconsumable_aggregate_policy(
    stock, resource_type, active, mode, operation, quantity
):
    resource = make_resource(resource_type, mode, active)
    db, audit = stock(resource)
    before = row_state(resource)
    if not active and operation in ROUTINE:
        with pytest.raises(ConflictError) as error:
            submit_stock(db, resource, operation, quantity)
        assert error.value.code == ERR_INACTIVE_RESOURCE
    else:
        with pytest.raises(ValidationError, match="Aggregate inventory operations"):
            submit_stock(db, resource, operation, quantity)
    assert row_state(resource) == before
    db.add.assert_not_called()
    db.flush.assert_not_called()
    db.commit.assert_not_called()
    audit.assert_not_called()


@pytest.mark.parametrize(("operation", "quantity"), OPERATIONS)
@pytest.mark.parametrize("active", (True, False))
def test_consumable_aggregate_behavior(stock, active, operation, quantity):
    resource = make_resource("consumable", "take_away", active)
    db, audit = stock(resource)
    if not active and operation in ROUTINE:
        with pytest.raises(ConflictError) as error:
            submit_stock(db, resource, operation, quantity)
        assert error.value.code == ERR_INACTIVE_RESOURCE
        db.add.assert_not_called()
        audit.assert_not_called()
        return

    _, movement, result_flag = submit_stock(db, resource, operation, quantity)
    expected_on_hand = (
        Decimal(quantity) if operation == "count" else 5 + Decimal(quantity)
    )
    zero = expected_on_hand == 5
    assert resource.on_hand_qty == expected_on_hand
    assert resource.inventory_revision == (4 if zero else 5)
    assert (
        resource.reserved_qty,
        resource.allocated_qty,
        resource.unavailable_qty,
    ) == (1, 0, 1)
    assert result_flag is zero
    if zero:
        assert movement is None
        db.add.assert_not_called()
    else:
        assert isinstance(movement, InventoryMovement)
        db.add.assert_called_once_with(movement)
    assert audit.call_args.kwargs["reason"] == "Inventory check"
    db.commit.assert_not_called()


@pytest.mark.parametrize(("operation", "quantity"), OPERATIONS)
@pytest.mark.parametrize("active", (True, False))
def test_existing_state_checks_precede_nonconsumable_policy(
    stock, operation, quantity, active
):
    resource = make_resource(active=active)
    db, audit = stock(resource)
    before = row_state(resource)
    with pytest.raises(ConflictError) as error:
        submit_stock(db, resource, operation, quantity, revision=3)
    expected = (
        ERR_INACTIVE_RESOURCE
        if not active and operation in ROUTINE
        else (ERR_STALE_INVENTORY_REVISION)
    )
    assert error.value.code == expected
    assert row_state(resource) == before
    db.add.assert_not_called()
    audit.assert_not_called()


def _query_result(row):
    result = Mock()
    result.one_or_none.return_value = row
    result.scalar_one.return_value = row
    result.scalar_one_or_none.return_value = row
    result.scalars.return_value.all.return_value = [row]
    result.first.return_value = row
    return result


def _ledger_hold_for_query(stmt, ledger, resource_id, asset_id):
    """Evaluate only the production query shapes against movement snapshots."""
    sql = str(stmt)
    assert "coalesce(sum(" in sql
    assert "inventory_movements.resource_id =" in sql
    rows = [
        (asset, after - before)
        for resource, asset, before, after in ledger
        if resource == resource_id
    ]
    if "outstanding_units" not in sql:
        assert "inventory_movements.asset_id =" in sql
        assert (
            "sum(inventory_movements.unavailable_after - inventory_movements.unavailable_before)"
            in sql
        )
        return sum((delta for asset, delta in rows if asset == asset_id), Decimal(0))

    assert "GROUP BY inventory_movements.asset_id" in sql
    assert (
        "HAVING sum(inventory_movements.unavailable_after - inventory_movements.unavailable_before) >"
        in sql
    )
    groups = {}
    for asset, delta in rows:
        if asset is None and "inventory_movements.asset_id IS NOT NULL" in sql:
            continue
        groups[asset] = groups.get(asset, Decimal(0)) + delta
    return sum((net for net in groups.values() if net > 0), Decimal(0))


class RestorationScenario:
    def __init__(self, workflow, resource_type, active, monkeypatch):
        self.workflow = workflow
        self.resource = make_resource(resource_type, active=active, unavailable=2)
        self.asset = ResourceAsset(
            id=uuid4(),
            resource_id=self.resource.id,
            resource_type=resource_type,
            asset_tag="UNIT-01",
            usage_mode="both",
            status="damaged",
            condition="damaged",
            is_bookable=False,
        )
        self.report = DamageReport(
            id=uuid4(),
            resource_id=self.resource.id,
            resource_type=resource_type,
            asset_id=self.asset.id,
            status="open",
            reported_at=NOW,
            reported_by=uuid4(),
        )
        self.job = MaintenanceRecord(
            id=uuid4(),
            resource_id=self.resource.id,
            resource_type=resource_type,
            asset_id=self.asset.id,
            status="planned",
        )
        self.current = self.report if workflow == "damage" else self.job
        self.actor = uuid4()
        self.hold = Decimal(1)
        self.total_held = Decimal(2)
        self.ledger = None
        self.allocation_status = None
        self.sibling_damage = False
        self.sibling_maintenance = False
        self.db = Mock(spec=Session)
        self.db.execute.side_effect = self.execute
        self.db.scalar.side_effect = lambda stmt: self.execute(stmt).scalar_one()
        self.audit = Mock()
        self.notify = Mock()
        for module in (damage, maintenance):
            monkeypatch.setattr(module, "require_active_user", Mock())
            monkeypatch.setattr(module, "record_audit_log", self.audit)
        monkeypatch.setattr(damage, "emit_notification", self.notify)

    def execute(self, stmt):
        [first, *_] = stmt.column_descriptions
        entity, expr = first["entity"], first["expr"]
        if entity is Resource:
            return _query_result(self.resource)
        if entity is ResourceAsset:
            return _query_result(self.asset)
        if entity is ResourceAllocation:
            statuses = next(
                c.right.value for c in stmt._where_criteria if c.left.key == "status"
            )
            return _query_result(
                uuid4() if self.allocation_status in statuses else None
            )
        if entity is InventoryMovement or entity is None:
            if self.ledger is not None:
                return _query_result(
                    _ledger_hold_for_query(
                        stmt, self.ledger, self.resource.id, self.asset.id
                    )
                )
            if "outstanding_units" in str(stmt):
                assert "GROUP BY inventory_movements.asset_id" in str(stmt)
                assert "HAVING sum(" in str(stmt)
                return _query_result(self.total_held)
            assert "inventory_movements.asset_id =" in str(stmt)
            assert "inventory_movements.resource_id =" in str(stmt)
            return _query_result(self.hold)
        record = self.report if entity is DamageReport else self.job
        if expr is entity:
            return _query_result(record)
        if len(stmt.column_descriptions) > 1:
            return _query_result(
                SimpleNamespace(
                    id=record.id,
                    asset_id=record.asset_id,
                    resource_id=record.resource_id,
                )
            )
        blocked = (
            self.sibling_damage if entity is DamageReport else self.sibling_maintenance
        )
        return _query_result(uuid4() if blocked else None)

    def complete(self, condition="good", **options):
        if self.workflow == "damage":
            return DamageReportService.resolve_damage_report(
                self.db,
                damage_report_id=self.report.id,
                resolved_by=self.actor,
                status="resolved",
                resolution_notes="Resolved",
                resolved_at=NOW,
                restore_asset_if_clear=options.pop("restore_asset_if_clear", True),
                restored_condition=condition,
                **options,
            )
        return MaintenanceService.complete_maintenance(
            self.db,
            maintenance_id=self.job.id,
            actual_start=NOW,
            actual_end=NOW,
            completion_notes="Inspected",
            inspected_by=self.actor,
            inspected_at=NOW,
            inspection_outcome=options.pop("inspection_outcome", "passed"),
            restored_condition=condition,
            **options,
        )

    def assert_completion(self, *, restored):
        assert self.current.status == (
            "resolved" if self.workflow == "damage" else "completed"
        )
        assert self.audit.call_args.kwargs["after_data"]["asset_restored"] is restored
        self.db.commit.assert_not_called()
        self.db.rollback.assert_not_called()


@pytest.fixture(params=("damage", "maintenance"))
def restoration(request, monkeypatch):
    return RestorationScenario(request.param, "asset", True, monkeypatch)


def assert_blocked(scenario, **options):
    before = [row_state(row) for row in (scenario.asset, scenario.resource)]
    assert scenario.complete(**options) is scenario.current
    assert [row_state(row) for row in (scenario.asset, scenario.resource)] == before
    scenario.db.add.assert_not_called()
    scenario.assert_completion(restored=False)


@pytest.mark.parametrize("status", ("active", "partially_returned"))
def test_restoration_blocked_by_open_allocation(restoration, status):
    restoration.allocation_status = status
    assert_blocked(restoration)


@pytest.mark.parametrize(
    "status", ("allocated", "reserved", "lost", "retired", "available")
)
def test_restoration_rejects_ineligible_source_state(restoration, status):
    restoration.asset.status = status
    assert_blocked(restoration)


def test_restoration_does_not_release_another_units_stock(restoration):
    restoration.hold = Decimal(0)
    before = row_state(restoration.resource)
    restoration.complete()
    assert restoration.asset.status == "available"
    assert row_state(restoration.resource) == before
    restoration.db.add.assert_not_called()
    restoration.assert_completion(restored=True)


@pytest.mark.parametrize("status", ("damaged", "maintenance"))
@pytest.mark.parametrize("resource_type", ("asset", "reusable_tool"))
@pytest.mark.parametrize("active", (False, True))
@pytest.mark.parametrize("workflow", ("damage", "maintenance"))
def test_eligible_restoration_releases_exactly_one_unit(
    workflow, active, resource_type, status, monkeypatch
):
    scenario = RestorationScenario(workflow, resource_type, active, monkeypatch)
    scenario.asset.status = status
    scenario.asset.condition = "unusable" if status == "maintenance" else "damaged"
    scenario.allocation_status = "returned"
    scenario.complete(condition="fair")
    scenario.assert_completion(restored=True)
    resource = scenario.resource
    assert (scenario.asset.status, scenario.asset.condition) == ("available", "fair")
    assert (resource.on_hand_qty, resource.reserved_qty, resource.allocated_qty) == (
        5,
        1,
        0,
    )
    assert (resource.unavailable_qty, resource.inventory_revision) == (1, 5)
    movement = scenario.db.add.call_args.args[0]
    assert isinstance(movement, InventoryMovement)
    assert (movement.asset_id, movement.resource_id) == (scenario.asset.id, resource.id)
    assert (movement.unavailable_before, movement.unavailable_after) == (2, 1)
    assert (movement.movement_type, movement.reference_id) == (
        "maintenance_complete",
        scenario.current.id,
    )
    after = [row_state(row) for row in (scenario.asset, resource, scenario.current)]
    with pytest.raises(ConflictError):
        scenario.complete()
    assert [
        row_state(row) for row in (scenario.asset, resource, scenario.current)
    ] == after
    scenario.db.add.assert_called_once_with(movement)
    scenario.audit.assert_called_once()


@pytest.mark.parametrize("condition", ("damaged", "unusable"))
def test_unsafe_condition_requires_explicit_restored_condition(restoration, condition):
    restoration.asset.condition = condition
    assert_blocked(restoration, condition=None)


@pytest.mark.parametrize("blockers", ((True, False), (False, True), (True, True)))
def test_sibling_workflows_block_release(restoration, blockers):
    restoration.asset.condition = "good"
    restoration.sibling_damage, restoration.sibling_maintenance = blockers
    assert_blocked(restoration, condition=None)


@pytest.mark.parametrize(("held", "unavailable"), ((-1, 2), (2, 2), (1, 0)))
def test_inconsistent_ledger_hold_does_not_change_asset_or_resource(
    restoration, held, unavailable
):
    restoration.hold = Decimal(held)
    restoration.resource.unavailable_qty = Decimal(unavailable)
    assert_blocked(restoration)


def test_unbacked_asset_holds_do_not_release_the_remaining_pool_unit(restoration):
    restoration.resource.unavailable_qty = Decimal(1)
    assert_blocked(restoration)


@pytest.mark.parametrize("resource_type", ("asset", "reusable_tool"))
@pytest.mark.parametrize("workflow", ("damage", "maintenance"))
@pytest.mark.parametrize(
    ("target", "pooled", "other", "unavailable", "outcome"),
    (
        pytest.param((1,), (1,), (), 1, "blocked", id="insufficient-pooled-backing"),
        pytest.param((1,), (1,), (), 2, "released", id="backed-pooled-hold"),
        pytest.param((1,), (1, -1), (), 1, "released", id="released-pooled-hold"),
        pytest.param((1,), (-1,), (), 1, "released", id="negative-pool-target-backed"),
        pytest.param(
            (1,), (-1,), (1,), 1, "blocked", id="negative-pool-cannot-offset-other"
        ),
        pytest.param(
            (1,), (1,), (1,), 2, "blocked", id="multiple-positive-obligations"
        ),
        pytest.param(
            (1,), (1,), (-1,), 1, "blocked", id="negative-asset-cannot-offset-pool"
        ),
        pytest.param((1, -1), (1,), (), 1, "status-only", id="target-net-zero"),
        pytest.param((1, -1, 1), (1,), (), 2, "released", id="repeated-target-hold"),
    ),
)
def test_pooled_ledger_backing(
    monkeypatch, workflow, resource_type, target, pooled, other, unavailable, outcome
):
    scenario = RestorationScenario(workflow, resource_type, True, monkeypatch)
    scenario.resource.unavailable_qty = Decimal(unavailable)
    scenario.ledger = [
        (
            scenario.resource.id,
            asset_id,
            Decimal(max(-delta, 0)),
            Decimal(max(delta, 0)),
        )
        for asset_id, deltas in (
            (scenario.asset.id, target),
            (None, pooled),
            (uuid4(), other),
        )
        for delta in deltas
    ]
    before = row_state(scenario.resource)

    if outcome == "blocked":
        assert_blocked(scenario)
        return

    scenario.complete()
    scenario.assert_completion(restored=True)
    assert (scenario.asset.status, scenario.asset.condition) == ("available", "good")
    if outcome == "released":
        before["unavailable_qty"] -= 1
        before["inventory_revision"] += 1
        [call] = scenario.db.add.call_args_list
        movement = call.args[0]
        assert isinstance(movement, InventoryMovement)
        assert movement.asset_id == scenario.asset.id
        assert movement.unavailable_before - movement.unavailable_after == Decimal(1)
    else:
        scenario.db.add.assert_not_called()
    assert row_state(scenario.resource) == before

    movement_count = scenario.db.add.call_count
    with pytest.raises(ConflictError):
        scenario.complete()
    assert scenario.db.add.call_count == movement_count
    assert row_state(scenario.resource) == before


def test_pooled_workflow_completion_has_no_asset_or_counter_effect(restoration):
    restoration.current.asset_id = None
    assert_blocked(restoration)


def test_invalid_restored_condition_leaves_all_business_state_unchanged(restoration):
    rows = (restoration.asset, restoration.resource, restoration.current)
    before = [row_state(row) for row in rows]
    with pytest.raises(ValidationError, match="restored_condition"):
        restoration.complete(condition="damaged")
    assert [row_state(row) for row in rows] == before
    restoration.db.execute.assert_not_called()
    restoration.db.flush.assert_not_called()
    restoration.audit.assert_not_called()
    restoration.notify.assert_not_called()


@pytest.mark.parametrize("first_workflow", ("damage", "maintenance"))
def test_last_workflow_releases_hold_once_after_overlap(monkeypatch, first_workflow):
    scenario = RestorationScenario(first_workflow, "reusable_tool", False, monkeypatch)
    scenario.asset.condition = "good"
    scenario.sibling_damage = first_workflow == "maintenance"
    scenario.sibling_maintenance = first_workflow == "damage"
    assert_blocked(scenario, condition=None)

    first = scenario.current
    scenario.workflow = "maintenance" if first_workflow == "damage" else "damage"
    scenario.current = (
        scenario.job if scenario.workflow == "maintenance" else scenario.report
    )
    scenario.sibling_damage = scenario.sibling_maintenance = False
    scenario.complete(condition=None)
    scenario.assert_completion(restored=True)
    assert (
        scenario.resource.unavailable_qty,
        scenario.resource.inventory_revision,
    ) == (1, 5)
    assert scenario.asset.status == "available"
    assert first.status in ("resolved", "completed")
    scenario.db.add.assert_called_once()


def test_linked_restoration_locks_fresh_parent_then_asset_then_workflow(restoration):
    restoration.complete()
    statements = [call.args[0] for call in restoration.db.execute.call_args_list]
    locks = [stmt for stmt in statements if stmt._for_update_arg is not None]
    model = DamageReport if restoration.workflow == "damage" else MaintenanceRecord
    assert [stmt.column_descriptions[0]["entity"] for stmt in locks] == [
        Resource,
        ResourceAsset,
        model,
    ]
    assert locks[0]._for_update_arg.key_share is True
    assert all(stmt.get_execution_options()["populate_existing"] for stmt in locks)
    assert all(stmt._for_update_arg is None for stmt in statements[4:])


def test_failed_inspection_retains_existing_no_counter_hold_behavior(monkeypatch):
    scenario = RestorationScenario("maintenance", "asset", True, monkeypatch)
    scenario.asset.status = "available"
    scenario.asset.condition = "good"
    scenario.hold = Decimal(0)
    before = row_state(scenario.resource)
    scenario.complete(inspection_outcome="failed")
    scenario.assert_completion(restored=False)
    assert scenario.asset.status == "maintenance"
    assert row_state(scenario.resource) == before
    scenario.db.add.assert_not_called()
