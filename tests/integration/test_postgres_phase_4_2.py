"""PostgreSQL runtime integration tests for Phase 4.2 (INV-002 & INV-005).

Authenticated strictly as ``makerspace_v2_test_runtime``.
"""

import uuid
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event

import pytest
from app.api import inventory as inventory_api
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import PERM_INVENTORY_MANAGE, PERM_INVENTORY_READ
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
    IdempotencyRecord,
    InventoryMovement,
    Permission,
    Resource,
    ResourceAsset,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.idempotency import compute_request_hash
from conftest import make_unique_suffix
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, func, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture(scope="module")
def rt_engine() -> Generator[Engine, None, None]:
    url = validate_v2_test_database_target(get_settings().test_runtime_database_url)
    engine = create_engine(url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            db_name, db_user = conn.execute(
                text("SELECT current_database(), current_user")
            ).one()
        assert db_name == "makerspace_v2_test"
        assert db_user == "makerspace_v2_test_runtime"
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Generator[None, None, None]:
    login_rate_limiter.reset()
    yield
    login_rate_limiter.reset()


def _make_client(rt_engine: Engine) -> TestClient:
    app = create_app()
    sf = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(_env_file=None, environment="development")

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: dev_settings
    return TestClient(app)


def _login(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": "http://localhost:5173"},
    )
    assert resp.status_code == 200, resp.text
    return {
        "Origin": "http://localhost:5173",
        "X-CSRF-Token": str(resp.json()["csrf_token"]),
    }


def _count_movements(pg_engine: Engine, resource_id: uuid.UUID) -> int:
    with Session(pg_engine) as db:
        return int(
            db.execute(
                select(func.count(InventoryMovement.id)).where(
                    InventoryMovement.resource_id == resource_id
                )
            ).scalar_one()
        )


def _check_transport_retries(pg_engine, clients, resource_id, machine_id, suffix):
    """Race independent sessions, then retry through the other transport."""

    def race(path, fields, target, transport, operation, key, expected_status=201):
        url = f"/api/v1/inventory/{path}"
        payload = {"reason": "Transport retry", **fields}
        before = _count_movements(pg_engine, target)
        barrier = Barrier(2)

        def submit(pair):
            client, headers = pair
            barrier.wait(timeout=10)
            body = payload.copy()
            if transport != "body":
                headers = {**headers, "Idempotency-Key": key}
            if transport != "header":
                body["idempotency_key"] = key if transport == "body" else f" {key} "
            return client.post(url, json=body, headers=headers)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(submit, clients))
        assert sorted(r.status_code for r in responses) == [200, expected_status]
        first, retry = sorted(responses, key=lambda r: r.json()["replayed"])
        assert first.status_code == expected_status
        original = first.json()
        assert original["replayed"] is False
        expected = {**original, "replayed": True}
        assert retry.status_code == 200
        assert retry.json() == expected

        client, headers = clients[0]
        keyed_headers = {**headers, "Idempotency-Key": key}
        keyed_body = {**payload, "idempotency_key": key}
        if transport == "header":
            cross = client.post(url, json=keyed_body, headers=headers)
        else:
            cross = client.post(url, json=payload, headers=keyed_headers)
        assert cross.status_code == 200
        assert cross.json() == expected
        dual = client.post(url, json=keyed_body, headers=keyed_headers)
        assert dual.status_code == 200
        assert dual.json() == expected
        changed = client.post(
            url, json={**payload, "reason": "Changed"}, headers=keyed_headers
        )
        assert changed.status_code == 409
        target_id = path.split("/")[1]
        different_target = client.post(
            url.replace(target_id, str(uuid.uuid4())),
            json=payload,
            headers=keyed_headers,
        )
        assert different_target.status_code == 409
        assert _count_movements(pg_engine, target) == before + 1
        with Session(pg_engine) as db:
            stored = db.scalars(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.idempotency_key == key,
                    IdempotencyRecord.operation == operation,
                )
            ).one()
            assert stored.response_body == original
            assert stored.response_status == expected_status
        return original

    for index, transport in enumerate(("header", "body", "dual")):
        # One actor can reuse the same key independently across all five operations.
        key = uuid.uuid4().hex
        if transport == "body":
            key = key.ljust(128, "x")
        elif transport == "dual":
            # The physical-count prefix pushes this ledger key beyond 100 characters.
            key = key.ljust(60, "x")
        prefix = f"resources/{resource_id}"
        race(
            f"{prefix}/receipts",
            {"quantity": "1"},
            resource_id,
            transport,
            "stock_receipt",
            key,
        )
        adjustment = race(
            f"{prefix}/adjustments",
            {"movement_type": "admin_correction", "quantity_delta": "1"},
            resource_id,
            transport,
            "stock_adjustment",
            key,
        )
        race(
            f"{prefix}/physical-counts",
            {
                "counted_quantity": str(20 + index),
                "expected_revision": adjustment["resource"]["inventory_revision"],
            },
            resource_id,
            transport,
            "physical_count",
            key,
        )
        registration = race(
            f"resources/{machine_id}/assets",
            {"asset_tag": f"W10-{index}-{suffix}"},
            machine_id,
            transport,
            "asset_register",
            key,
        )
        race(
            f"assets/{registration['asset']['id']}/retire",
            {},
            machine_id,
            transport,
            "asset_retire",
            key,
            expected_status=200,
        )
        after_retirement = clients[0][0].post(
            f"/api/v1/inventory/resources/{machine_id}/assets",
            json={
                "asset_tag": f" W10-{index}-{suffix} ",
                "reason": " Transport retry ",
                "condition": "good",
                "is_bookable": False,
                "serial_number": None,
                "location": " ",
                "notes": None,
            },
            headers={**clients[0][1], "Idempotency-Key": key},
        )
        assert after_retirement.status_code == 200, after_retirement.text
        assert after_retirement.json() == {**registration, "replayed": True}


def _inventory_effects(engine, resource_id):
    with Session(engine) as db:
        resource = db.get(Resource, resource_id)
        return (
            resource.on_hand_qty,
            resource.inventory_revision,
            db.scalar(select(func.count()).select_from(InventoryMovement)),
            db.scalar(select(func.count()).select_from(ResourceAsset)),
            db.scalar(select(func.count()).select_from(AuditLog)),
            db.scalar(select(func.count()).select_from(IdempotencyRecord)),
        )


def _check_w18_numeric_boundaries(
    pg_engine, client, headers, consumable_id, machine_id
):
    base = "/api/v1/inventory"
    max_qty = "99999999999.999"
    too_large = "100000000000"

    def mutate(target, path, body, key=None):
        return client.post(
            f"{base}/resources/{target}/{path}",
            json={**body, "reason": "W18 boundary"},
            headers={**headers, "Idempotency-Key": key or uuid.uuid4().hex},
        )

    def reject(target, path, operation, body, status=422, code="VALIDATION_ERROR"):
        key = uuid.uuid4().hex
        before = _inventory_effects(pg_engine, target)
        result = mutate(target, path, body, key)
        assert result.status_code == status, result.text
        assert result.json()["code"] == code
        assert _inventory_effects(pg_engine, target) == before
        outcome = client.get(
            f"{base}/operations/{operation}/outcome",
            params={"target_id": str(target)},
            headers={**headers, "Idempotency-Key": key},
        )
        assert outcome.status_code == 200, outcome.text
        assert outcome.json()["outcome"] == "unknown"

    # Use the isolated owner fixture to seed representable counters while preserving old ledger rows.
    with Session(pg_engine) as db:
        cons_row = db.get(Resource, consumable_id)
        assert cons_row.reserved_qty == 0
        assert cons_row.unavailable_qty == 0
        cons_row.on_hand_qty = Decimal(0)
        mach_row = db.get(Resource, machine_id)
        assert mach_row.reserved_qty == 0
        assert mach_row.unavailable_qty == 0
        mach_row.on_hand_qty = Decimal(99999999998)
        db.commit()

    reject(consumable_id, "receipts", "stock_receipt", {"quantity": too_large})
    key = uuid.uuid4().hex
    first = mutate(consumable_id, "receipts", {"quantity": max_qty}, key)
    assert first.status_code == 201, first.text
    assert Decimal(first.json()["resource"]["on_hand_qty"]) == Decimal(max_qty)
    reject(consumable_id, "receipts", "stock_receipt", {"quantity": "0.001"})
    reject(
        consumable_id,
        "adjustments",
        "stock_adjustment",
        {
            "movement_type": "admin_correction",
            "quantity_delta": "0.001",
        },
    )
    negative = mutate(
        consumable_id,
        "adjustments",
        {
            "movement_type": "loss_write_off",
            "quantity_delta": "-" + max_qty,
        },
    )
    assert negative.status_code == 201, negative.text
    assert Decimal(negative.json()["resource"]["on_hand_qty"]) == 0
    reject(
        consumable_id,
        "adjustments",
        "stock_adjustment",
        {
            "movement_type": "loss_write_off",
            "quantity_delta": "-0.001",
        },
        status=409,
        code="INSUFFICIENT_STOCK",
    )

    before_replay = _inventory_effects(pg_engine, consumable_id)
    replay = mutate(consumable_id, "receipts", {"quantity": max_qty + "0"}, key)
    assert replay.status_code == 200
    assert replay.json() == {**first.json(), "replayed": True}
    assert _inventory_effects(pg_engine, consumable_id) == before_replay

    revision = negative.json()["resource"]["inventory_revision"]
    # Historical rounded replay compatibility: a legitimate committed 0.000 count
    # replays for 1E-1000030 on the same key, while a new key rejects with 422.
    hist_key = uuid.uuid4().hex
    hist_first = mutate(
        consumable_id,
        "physical-counts",
        {"counted_quantity": "0.000", "expected_revision": revision},
        hist_key,
    )
    assert hist_first.status_code == 200, hist_first.text
    assert hist_first.json()["no_change"] is True
    before_hist = _inventory_effects(pg_engine, consumable_id)
    hist_replay = mutate(
        consumable_id,
        "physical-counts",
        {"counted_quantity": "1E-1000030", "expected_revision": revision},
        hist_key,
    )
    assert hist_replay.status_code == 200, hist_replay.text
    assert hist_replay.json() == {**hist_first.json(), "replayed": True}
    assert _inventory_effects(pg_engine, consumable_id) == before_hist
    reject(
        consumable_id,
        "physical-counts",
        "physical_count",
        {"counted_quantity": "1E-1000030", "expected_revision": revision},
    )

    reject(
        consumable_id,
        "physical-counts",
        "physical_count",
        {
            "counted_quantity": too_large,
            "expected_revision": revision,
        },
    )
    count = mutate(
        consumable_id,
        "physical-counts",
        {
            "counted_quantity": max_qty,
            "expected_revision": revision,
        },
    )
    assert count.status_code == 201, count.text
    assert Decimal(count.json()["resource"]["on_hand_qty"]) == Decimal(max_qty)

    reject(machine_id, "receipts", "stock_receipt", {"quantity": "0.5"})
    machine_rev = client.get(f"{base}/resources/{machine_id}").json()["inventory_revision"]
    reject(
        machine_id,
        "physical-counts",
        "physical_count",
        {"counted_quantity": "99999999998.5", "expected_revision": machine_rev},
    )
    registered = mutate(machine_id, "assets", {"asset_tag": f"W18-{uuid.uuid4().hex}"})
    assert registered.status_code == 201, registered.text
    assert Decimal(registered.json()["resource"]["on_hand_qty"]) == Decimal(99999999999)
    reject(
        machine_id, "assets", "asset_register", {"asset_tag": f"W18-{uuid.uuid4().hex}"}
    )


def _check_legacy_barrier(
    engine, client, headers, other, resource_id, machine_id, actor
):
    prefix = f"/api/v1/inventory/resources/{resource_id}"
    machine = f"/api/v1/inventory/resources/{machine_id}/assets"
    revision = client.get(prefix).json()["inventory_revision"]
    actor_prefix = actor.hex[:12]
    cases = [
        (f"{prefix}/receipts", {"quantity": "1"}, ["stock_receipt"]),
        (
            f"{prefix}/adjustments",
            {"movement_type": "admin_correction", "quantity_delta": "1"},
            ["admin_correction", f"admin_correction:{actor_prefix}"],
        ),
        (
            f"{prefix}/physical-counts",
            {"counted_quantity": "30", "expected_revision": revision},
            [f"consumable_adjustment:physical_count:{actor_prefix}"],
        ),
        (
            machine,
            {},
            [
                "stock_receipt",
                f"stock_receipt:{actor_prefix}",
                f"stock_receipt:asset_register:{actor_prefix}",
            ],
        ),
    ]
    # Counts are performed first so the captured revision remains current.
    for index in (2, 0, 1, 3):
        path, fields, namespaces = cases[index]
        for namespace in namespaces:
            key = uuid.uuid4().hex
            body = {"reason": "Legacy fixture", **fields}
            if index == 3:
                body["asset_tag"] = f"legacy-{key}"
            keyed = {**headers, "Idempotency-Key": key}
            first = client.post(path, json=body, headers=keyed)
            assert first.status_code == 201, first.text
            movement = uuid.UUID(first.json()["movement"]["id"])
            with Session(engine) as db:
                db.get(
                    InventoryMovement, movement
                ).idempotency_key = f"{namespace}:{key}"
                db.execute(
                    delete(IdempotencyRecord).where(
                        IdempotencyRecord.idempotency_key == key
                    )
                )
                db.commit()
            target = machine_id if index == 3 else resource_id
            before = _inventory_effects(engine, target)
            retry_body = (
                {**body, "asset_tag": f"replacement-{key}"} if index == 3 else body
            )
            retry = client.post(path, json=retry_body, headers=keyed)
            assert retry.status_code == 409, retry.text
            assert "Reconcile before retrying" in retry.json()["detail"]
            assert retry.json()["code"] == "LEGACY_RECONCILIATION_REQUIRED"
            assert _inventory_effects(engine, target) == before

            if index == 0:
                other_client, other_headers = other
                independent = other_client.post(
                    path, json=body, headers={**other_headers, "Idempotency-Key": key}
                )
                assert independent.status_code == 201, independent.text
                assert independent.json()["movement"]["id"] != str(movement)
                # Seed a second applicable namespace with the original actor.
                extra = client.post(
                    path,
                    json=body,
                    headers={**headers, "Idempotency-Key": f"extra-{key}"},
                )
                assert extra.status_code == 201, extra.text
                with Session(engine) as db:
                    db.get(
                        InventoryMovement, uuid.UUID(extra.json()["movement"]["id"])
                    ).idempotency_key = f"stock_receipt:{actor_prefix}:{key}"
                    db.execute(
                        delete(IdempotencyRecord).where(
                            IdempotencyRecord.idempotency_key == f"extra-{key}"
                        )
                    )
                    db.commit()
                before = _inventory_effects(engine, target)
                ambiguous = client.post(path, json=body, headers=keyed)
                assert ambiguous.status_code == 409
                assert (
                    "conflicting legacy inventory evidence"
                    in ambiguous.json()["detail"]
                )
                assert _inventory_effects(engine, target) == before

            if index == 3:
                asset_id = first.json()["asset"]["id"]
                retire_path = f"/api/v1/inventory/assets/{asset_id}/retire"
                retire_key = f"ret-{key}"
                retire_headers = {**headers, "Idempotency-Key": retire_key}
                retired = client.post(
                    retire_path, json={"reason": "Retire"}, headers=retire_headers
                )
                assert retired.status_code == 200, retired.text
                with Session(engine) as db:
                    row = db.get(
                        InventoryMovement, uuid.UUID(retired.json()["movement"]["id"])
                    )
                    namespace = (
                        "retirement_disposal"
                        if namespace == "stock_receipt"
                        else (f"retirement_disposal:{actor_prefix}")
                    )
                    row.idempotency_key = f"{namespace}:{retire_key}"
                    db.execute(
                        delete(IdempotencyRecord).where(
                            IdempotencyRecord.idempotency_key == retire_key
                        )
                    )
                    db.commit()
                before = _inventory_effects(engine, target)
                retry = client.post(
                    retire_path, json={"reason": "Retire"}, headers=retire_headers
                )
                assert retry.status_code == 409
                assert "Reconcile before retrying" in retry.json()["detail"]
                assert _inventory_effects(engine, target) == before


def _check_rollback_and_races(engine, clients, resource_id, monkeypatch):
    path = f"/api/v1/inventory/resources/{resource_id}"
    client, headers = clients[0]
    store = inventory_api.store_idempotency_record
    for after_flush in (False, True):
        key = uuid.uuid4().hex
        keyed = {**headers, "Idempotency-Key": key}
        body = {"quantity": "1", "reason": "Rollback"}
        before = _inventory_effects(engine, resource_id)

        def fail(*args, flush_first=after_flush, **kwargs):
            if flush_first:
                store(*args, **kwargs)
            raise RuntimeError("forced W10 rollback")

        with monkeypatch.context() as patch:
            patch.setattr(inventory_api, "store_idempotency_record", fail)
            with pytest.raises(RuntimeError, match="forced W10 rollback"):
                client.post(f"{path}/receipts", json=body, headers=keyed)
        assert _inventory_effects(engine, resource_id) == before
        assert (
            client.post(f"{path}/receipts", json=body, headers=keyed).status_code == 201
        )

    for no_change in (True, False):
        key = uuid.uuid4().hex
        barrier = Barrier(2)
        before = _inventory_effects(engine, resource_id)
        current = client.get(path).json()

        def submit(
            item, no_change=no_change, current=current, barrier=barrier, key=key
        ):
            index, (tc, auth) = item
            endpoint = "physical-counts" if no_change else "receipts"
            body = (
                {
                    "counted_quantity": current["on_hand_qty"],
                    "expected_revision": current["inventory_revision"],
                }
                if no_change
                else {"quantity": str(index + 1)}
            )
            barrier.wait(timeout=10)
            return tc.post(
                f"{path}/{endpoint}",
                json={**body, "reason": "Race"},
                headers={**auth, "Idempotency-Key": key},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, enumerate(clients)))
        after = _inventory_effects(engine, resource_id)
        assert after[-2:] == (before[-2] + 1, before[-1] + 1)
        assert sorted(response.status_code for response in results) == (
            [200, 200] if no_change else [201, 409]
        )
        if no_change:
            assert sorted(response.json()["replayed"] for response in results) == [
                False,
                True,
            ]
            assert after[:4] == before[:4]
        else:
            assert after[1:4] == (before[1] + 1, before[2] + 1, before[3])


def test_phase_4_2_inventory_revision_and_durable_idempotency(
    rt_engine: Engine,
    pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        mgr_role = Role(name=f"p42_mgr_{suffix}")
        db.add(mgr_role)
        db.flush()
        role_ids.append(mgr_role.id)
        db.add_all(
            [
                RolePermission(role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(
                    role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
            ]
        )

        pw_hash = hash_password(password)
        mgr1 = User(
            full_name="Manager One",
            email=f"p42-m1-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        mgr2 = User(
            full_name="Manager Two",
            email=f"p42-m2-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([mgr1, mgr2])
        db.flush()
        user_ids.extend([mgr1.id, mgr2.id])
        db.add_all(
            [
                UserRole(user_id=mgr1.id, role_id=mgr_role.id),
                UserRole(user_id=mgr2.id, role_id=mgr_role.id),
            ]
        )

        cat = Category(name=f"P42 Cat {suffix}", slug=f"p42-{suffix}")
        db.add(cat)
        db.flush()

        cons1 = Resource(
            category_id=cat.id,
            sku=f"P42-C1-{suffix}",
            name="Resin A",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="L",
            low_stock_threshold=Decimal("1.000"),
        )
        cons2 = Resource(
            category_id=cat.id,
            sku=f"P42-C2-{suffix}",
            name="Resin B",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="L",
            low_stock_threshold=Decimal("1.000"),
        )
        machine = Resource(
            category_id=cat.id,
            sku=f"P42-M1-{suffix}",
            name="Prusa Printer",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(1),
        )
        db.add_all([cons1, cons2, machine])
        db.commit()
        cons1_id, cons2_id, machine_id = cons1.id, cons2.id, machine.id

    try:
        c1 = _make_client(rt_engine)
        h1 = _login(c1, f"p42-m1-{suffix}@example.edu", password)

        # 1. Starts at inventory_revision = "0"
        initial = c1.get(f"/api/v1/inventory/resources/{cons1_id}").json()
        assert initial["inventory_revision"] == "0"

        # Metadata-only PATCH does NOT bump inventory_revision
        upd = c1.patch(
            f"/api/v1/inventory/resources/{cons1_id}",
            json={"location": "Rack 4"},
            headers=h1,
        ).json()
        assert upd["inventory_revision"] == "0"

        # Excess decimal precision (>3 places) rejected -> 422
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons1_id}/receipts",
                json={"quantity": "1.2345", "reason": "Too precise"},
                headers={**h1, "Idempotency-Key": uuid.uuid4().hex},
            ).status_code
            == 422
        )

        # 2. Receipt with idempotency_key bumps revision 0 -> 1
        rcpt_key = f"rcpt-42-{suffix}"
        r1 = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/receipts",
            json={
                "quantity": "10.5",
                "reason": "Initial PO",
                "expected_revision": "0",
                "idempotency_key": rcpt_key,
            },
            headers=h1,
        )
        assert r1.status_code == 201, r1.text
        assert r1.json()["resource"]["inventory_revision"] == "1"
        assert r1.json()["replayed"] is False

        # Equivalent decimal "10.500" replays 200 OK even via a brand-new client (restart sim)
        c1_restart = _make_client(rt_engine)
        h1_restart = _login(c1_restart, f"p42-m1-{suffix}@example.edu", password)
        r1_rep = c1_restart.post(
            f"/api/v1/inventory/resources/{cons1_id}/receipts",
            json={
                "quantity": "10.500",
                "reason": "Initial PO",
                "expected_revision": "0",
                "idempotency_key": rcpt_key,
            },
            headers=h1_restart,
        )
        assert r1_rep.status_code == 200, r1_rep.text
        assert r1_rep.json()["replayed"] is True
        assert r1_rep.json()["movement"]["id"] == r1.json()["movement"]["id"]
        assert _count_movements(pg_engine, cons1_id) == 1

        # Cross-target reuse -> 409
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons2_id}/receipts",
                json={
                    "quantity": "10.500",
                    "reason": "Initial PO",
                    "expected_revision": "0",
                    "idempotency_key": rcpt_key,
                },
                headers=h1,
            ).status_code
            == 409
        )

        # Conflicting payload reuse -> 409
        assert (
            c1.post(
                f"/api/v1/inventory/resources/{cons1_id}/receipts",
                json={
                    "quantity": "11.000",
                    "reason": "Initial PO",
                    "expected_revision": "0",
                    "idempotency_key": rcpt_key,
                },
                headers=h1,
            ).status_code
            == 409
        )

        # Different actor reusing same idempotency_key is isolated (allowed)
        c2 = _make_client(rt_engine)
        h2 = _login(c2, f"p42-m2-{suffix}@example.edu", password)
        r_m2 = c2.post(
            f"/api/v1/inventory/resources/{cons2_id}/receipts",
            json={
                "quantity": "5.000",
                "reason": "Actor 2 PO",
                "idempotency_key": rcpt_key,
            },
            headers=h2,
        )
        assert r_m2.status_code == 201, r_m2.text

        # Stale expected_revision on adjustment -> 409, no movement, no revision bump
        stale_adjustment = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/adjustments",
            json={
                "movement_type": "consumable_adjustment",
                "quantity_delta": "-1.000",
                "reason": "Stale attempt",
                "expected_revision": "0",
            },
            headers={**h1, "Idempotency-Key": uuid.uuid4().hex},
        )
        assert stale_adjustment.status_code == 409
        assert stale_adjustment.json()["code"] == "STALE_INVENTORY_REVISION"
        assert _count_movements(pg_engine, cons1_id) == 1

        # 3. Physical count: zero-diff keeps revision & writes NO movement
        pc_zero = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
            json={
                "counted_quantity": "10.500",
                "expected_revision": "1",
                "reason": "Verified shelf",
                "idempotency_key": f"pc-zero-{suffix}",
            },
            headers=h1,
        )
        assert pc_zero.status_code == 200, pc_zero.text
        assert pc_zero.json()["no_change"] is True
        assert pc_zero.json()["movement"] is None
        assert pc_zero.json()["resource"]["inventory_revision"] == "1"
        assert _count_movements(pg_engine, cons1_id) == 1

        # Two concurrent physical counts with same expected_revision=1 -> 1 succeeds, 1 gets 409
        def _count(qty: str, key: str) -> int:
            tc = _make_client(rt_engine)
            th = _login(tc, f"p42-m1-{suffix}@example.edu", password)
            return tc.post(
                f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
                json={
                    "counted_quantity": qty,
                    "expected_revision": "1",
                    "reason": f"Concurrent count {qty}",
                    "idempotency_key": key,
                },
                headers=th,
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_count, "8.000", f"pc-c1-{suffix}")
            f2 = pool.submit(_count, "9.000", f"pc-c2-{suffix}")
            assert sorted([f1.result(), f2.result()]) == [201, 409]

        assert (
            c1.get(f"/api/v1/inventory/resources/{cons1_id}").json()["inventory_revision"] == "2"
        )

        # 4. Asset registration & retirement durable replay + concurrent duplicate
        reg_key = f"reg-dup-{suffix}"
        def _reg() -> tuple[int, bool]:
            tc = _make_client(rt_engine)
            th = _login(tc, f"p42-m1-{suffix}@example.edu", password)
            resp = tc.post(
                f"/api/v1/inventory/resources/{machine_id}/assets",
                json={
                    "asset_tag": f"PRUSA-1-{suffix}",
                    "is_bookable": True,
                    "reason": "Commission",
                    "idempotency_key": reg_key,
                },
                headers=th,
            )
            return resp.status_code, bool(resp.json().get("replayed", False))

        with ThreadPoolExecutor(max_workers=2) as pool:
            r_pair = list(pool.map(lambda _: _reg(), range(2)))
        assert sorted(r_pair) == [(200, True), (201, False)]
        assert _count_movements(pg_engine, machine_id) == 1

        # Replay after retiring asset: register replay still 200; retire replay still 200
        asset_id = c1.get(f"/api/v1/inventory/resources/{machine_id}/assets").json()[
            "items"
        ][0]["id"]
        ret_key = f"ret-42-{suffix}"
        ret1 = c1.post(
            f"/api/v1/inventory/assets/{asset_id}/retire",
            json={"reason": "Decommissioned", "idempotency_key": ret_key},
            headers=h1,
        )
        assert ret1.status_code == 200, ret1.text
        assert ret1.json()["replayed"] is False
        assert ret1.json()["resource"]["inventory_revision"] == "2"

        ret2 = c1.post(
            f"/api/v1/inventory/assets/{asset_id}/retire",
            json={"reason": "Decommissioned", "idempotency_key": ret_key},
            headers=h1,
        )
        assert ret2.status_code == 200, ret2.text
        assert ret2.json()["replayed"] is True
        assert ret2.json()["movement"]["id"] == ret1.json()["movement"]["id"]

        # Replay the original zero-difference snapshot even after another count changed stock.
        zero_retry = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
            json={
                "counted_quantity": "10.5",
                "expected_revision": "1",
                "reason": "Verified shelf",
            },
            headers={**h1, "Idempotency-Key": f"pc-zero-{suffix}"},
        )
        assert zero_retry.status_code == 200
        assert zero_retry.json() == {**pc_zero.json(), "replayed": True}
        assert _count_movements(pg_engine, cons1_id) == 2
        # W13: zero-diff physical count populates top-level AuditLog.reason once (no dup on replay)
        with Session(pg_engine) as chk:
            pc_audits = chk.execute(
                select(AuditLog.reason, AuditLog.after_data).where(
                    AuditLog.entity_type == "resource",
                    AuditLog.entity_id == cons1_id,
                    AuditLog.action == "inventory.physical_count_verified",
                )
            ).all()
            assert len(pc_audits) == 1
            assert pc_audits[0].reason == "Verified shelf"
            assert pc_audits[0].after_data["reason"] == "Verified shelf"
        _check_transport_retries(
            pg_engine,
            [(c1, h1), (c1_restart, h1_restart)],
            cons2_id,
            machine_id,
            suffix,
        )

        _check_legacy_barrier(
            pg_engine, c1, h1, (c2, h2), cons2_id, machine_id, user_ids[0]
        )
        _check_rollback_and_races(
            pg_engine, [(c1, h1), (c1_restart, h1_restart)], cons2_id, monkeypatch
        )

        _check_w18_numeric_boundaries(pg_engine, c1, h1, cons2_id, machine_id)

        stock_path = f"/api/v1/inventory/resources/{cons1_id}"
        adjustment_body = {
            "movement_type": "consumable_adjustment",
            "quantity_delta": "1",
            "reason": "Before deactivation",
        }
        adj_headers = {**h1, "Idempotency-Key": uuid.uuid4().hex}
        adjustment = c1.post(
            f"{stock_path}/adjustments", json=adjustment_body, headers=adj_headers
        )
        assert adjustment.status_code == 201, adjustment.text

        deactivated = c1.post(f"{stock_path}/deactivate", headers=h1)
        assert deactivated.status_code == 200, deactivated.text
        receipt_body = {
            "quantity": "10.500",
            "reason": "Initial PO",
            "expected_revision": 0,
        }
        receipt_headers = {**h1, "Idempotency-Key": rcpt_key}
        for endpoint, fields, headers, original in (
            ("receipts", receipt_body, receipt_headers, r1),
            ("adjustments", adjustment_body, adj_headers, adjustment),
        ):
            replay = c1.post(f"{stock_path}/{endpoint}", json=fields, headers=headers)
            assert replay.status_code == 200, replay.text
            assert replay.json() == {**original.json(), "replayed": True}
            blocked = c1.post(
                f"{stock_path}/{endpoint}",
                json={k: v for k, v in fields.items() if k != "expected_revision"},
                headers={**h1, "Idempotency-Key": uuid.uuid4().hex},
            )
            assert blocked.status_code == 409

        with Session(pg_engine) as db:
            db.execute(delete(UserRole).where(UserRole.user_id == user_ids[0]))
            db.commit()
        denied = c1.post(
            f"{stock_path}/receipts", json=receipt_body, headers=receipt_headers
        )
        assert denied.status_code == 403
        assert "resource" not in denied.json()

        # 5. Verify idempotency_records never auto-expire & runtime role is append-only
        with Session(pg_engine) as chk:
            expiries = chk.execute(select(IdempotencyRecord.expires_at)).scalars().all()
            assert len(expiries) > 0
            assert all(e is None for e in expiries)

        with rt_engine.connect() as conn:
            with pytest.raises(ProgrammingError):
                conn.execute(
                    text("UPDATE idempotency_records SET response_status = 200")
                )
            conn.rollback()
            with pytest.raises(ProgrammingError):
                conn.execute(text("DELETE FROM idempotency_records"))
            conn.rollback()
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(
                delete(RolePermission).where(RolePermission.role_id.in_(role_ids))
            )
            if created_perm_ids:
                cl.execute(
                    delete(Permission).where(Permission.id.in_(created_perm_ids))
                )
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()


def test_shared_12_char_actor_prefix_isolation(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Prepared Phase 4.4.1F PostgreSQL regression (NOT executed during Phase 4.4.1F).

    Verifies that two distinct actors sharing the first 12 UUID hex digits can
    independently execute and replay all 5 inventory mutations with the same
    ``Idempotency-Key``, while legacy 12-char ledger evidence without a durable
    record still fails closed with HTTP 409.
    """
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    prefix_hex = uuid.uuid4().hex[:12]
    actor1_id = uuid.UUID(f"{prefix_hex[:8]}-{prefix_hex[8:12]}-4000-8000-000000000001")
    actor2_id = uuid.UUID(f"{prefix_hex[:8]}-{prefix_hex[8:12]}-4000-8000-000000000002")
    assert actor1_id.hex[:12] == actor2_id.hex[:12]

    user_ids = [actor1_id, actor2_id]
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        mgr_role = Role(name=f"p441f_mgr_{suffix}")
        db.add(mgr_role)
        db.flush()
        role_ids.append(mgr_role.id)
        db.add_all(
            [
                RolePermission(role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(
                    role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
            ]
        )

        pw_hash = hash_password(password)
        db.add_all(
            [
                User(
                    id=actor1_id,
                    full_name="Prefix Actor One",
                    email=f"p441f-a1-{suffix}@example.edu",
                    password_hash=pw_hash,
                    is_active=True,
                ),
                User(
                    id=actor2_id,
                    full_name="Prefix Actor Two",
                    email=f"p441f-a2-{suffix}@example.edu",
                    password_hash=pw_hash,
                    is_active=True,
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                UserRole(user_id=actor1_id, role_id=mgr_role.id),
                UserRole(user_id=actor2_id, role_id=mgr_role.id),
            ]
        )

        cat = Category(name=f"P441F Cat {suffix}", slug=f"p441f-{suffix}")
        db.add(cat)
        db.flush()

        cons1 = Resource(
            category_id=cat.id,
            sku=f"P441F-C1-{suffix}",
            name="Filament A",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            low_stock_threshold=Decimal("1.000"),
        )
        cons2 = Resource(
            category_id=cat.id,
            sku=f"P441F-C2-{suffix}",
            name="Filament B",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            low_stock_threshold=Decimal("1.000"),
        )
        machine = Resource(
            category_id=cat.id,
            sku=f"P441F-M1-{suffix}",
            name="CNC Router",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(1),
        )
        db.add_all([cons1, cons2, machine])
        db.commit()
        cons1_id, cons2_id, machine_id = cons1.id, cons2.id, machine.id

    try:
        c1 = _make_client(rt_engine)
        c2 = _make_client(rt_engine)
        h1 = _login(c1, f"p441f-a1-{suffix}@example.edu", password)
        h2 = _login(c2, f"p441f-a2-{suffix}@example.edu", password)
        shared_key = f"shared-{suffix}"

        # 1. All 5 mutations with identical Idempotency-Key across both actors.
        for label, client, headers, actor_id, res_id in (
            ("a1", c1, h1, actor1_id, cons1_id),
            ("a2", c2, h2, actor2_id, cons2_id),
        ):
            keyed = {**headers, "Idempotency-Key": shared_key}
            res_path = f"/api/v1/inventory/resources/{res_id}"

            rcpt = client.post(
                f"{res_path}/receipts",
                json={"quantity": "5.000", "reason": f"{label} receipt"},
                headers=keyed,
            )
            assert rcpt.status_code == 201, rcpt.text

            adj = client.post(
                f"{res_path}/adjustments",
                json={
                    "movement_type": "admin_correction",
                    "quantity_delta": "1.000",
                    "reason": f"{label} adj",
                },
                headers=keyed,
            )
            assert adj.status_code == 201, adj.text

            pc = client.post(
                f"{res_path}/physical-counts",
                json={
                    "counted_quantity": "8.000",
                    "expected_revision": adj.json()["resource"]["inventory_revision"],
                    "reason": f"{label} count",
                },
                headers=keyed,
            )
            assert pc.status_code == 201, pc.text

            reg = client.post(
                f"/api/v1/inventory/resources/{machine_id}/assets",
                json={"asset_tag": f"P441F-{label}-{suffix}", "reason": f"{label} reg"},
                headers=keyed,
            )
            assert reg.status_code == 201, reg.text
            asset_id = reg.json()["asset"]["id"]

            ret = client.post(
                f"/api/v1/inventory/assets/{asset_id}/retire",
                json={"reason": f"{label} retire"},
                headers=keyed,
            )
            assert ret.status_code == 200, ret.text

            # Verify full 32-char actor UUID prefix in newly written movement keys.
            with Session(pg_engine) as db:
                rcpt_mv = db.get(InventoryMovement, uuid.UUID(rcpt.json()["movement"]["id"]))
                assert rcpt_mv.idempotency_key == f"stock_receipt:{actor_id.hex}:{shared_key}"
                adj_mv = db.get(InventoryMovement, uuid.UUID(adj.json()["movement"]["id"]))
                assert adj_mv.idempotency_key == f"admin_correction:{actor_id.hex}:{shared_key}"
                pc_mv = db.get(InventoryMovement, uuid.UUID(pc.json()["movement"]["id"]))
                assert pc_mv.idempotency_key == (
                    f"consumable_adjustment:physical_count:{actor_id.hex}:{shared_key}"
                )
                reg_mv = db.get(InventoryMovement, uuid.UUID(reg.json()["movement"]["id"]))
                assert reg_mv.idempotency_key == (
                    f"stock_receipt:asset_register:{actor_id.hex}:{shared_key}"
                )
                ret_mv = db.get(InventoryMovement, uuid.UUID(ret.json()["movement"]["id"]))
                assert ret_mv.idempotency_key == (
                    f"retirement_disposal:{actor_id.hex}:{shared_key}"
                )

            # Actor-specific exact replay returns 200 with replayed=True.
            rcpt_replay = client.post(
                f"{res_path}/receipts",
                json={"quantity": "5.000", "reason": f"{label} receipt"},
                headers=keyed,
            )
            assert rcpt_replay.status_code == 200
            assert rcpt_replay.json() == {**rcpt.json(), "replayed": True}

        # 2. Existing 12-char legacy ledger evidence without durable record -> 409.
        legacy_key = f"leg12-{suffix}"
        leg_rcpt = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/receipts",
            json={"quantity": "1.000", "reason": "Legacy 12-char"},
            headers={**h1, "Idempotency-Key": legacy_key},
        )
        assert leg_rcpt.status_code == 201, leg_rcpt.text
        with Session(pg_engine) as db:
            mv = db.get(InventoryMovement, uuid.UUID(leg_rcpt.json()["movement"]["id"]))
            mv.idempotency_key = f"stock_receipt:{prefix_hex}:{legacy_key}"
            db.execute(
                delete(IdempotencyRecord).where(
                    IdempotencyRecord.actor_id == actor1_id,
                    IdempotencyRecord.idempotency_key == legacy_key,
                )
            )
            db.commit()
        before_leg = _inventory_effects(pg_engine, cons1_id)
        blocked_leg = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/receipts",
            json={"quantity": "1.000", "reason": "Legacy 12-char"},
            headers={**h1, "Idempotency-Key": legacy_key},
        )
        assert blocked_leg.status_code == 409
        assert "Reconcile before retrying" in blocked_leg.json()["detail"]
        assert _inventory_effects(pg_engine, cons1_id) == before_leg

        # 3. Long-key physical count stores NULL ledger key and replays durably.
        long_key = ("pc-long-" + uuid.uuid4().hex).ljust(40, "x")
        cur_rev = c1.get(f"/api/v1/inventory/resources/{cons1_id}").json()["inventory_revision"]
        pc_long = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
            json={
                "counted_quantity": "10.000",
                "expected_revision": cur_rev,
                "reason": "Long key count",
            },
            headers={**h1, "Idempotency-Key": long_key},
        )
        assert pc_long.status_code == 201, pc_long.text
        with Session(pg_engine) as db:
            long_mv = db.get(InventoryMovement, uuid.UUID(pc_long.json()["movement"]["id"]))
            assert long_mv.idempotency_key is None
        pc_long_replay = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
            json={
                "counted_quantity": "10.000",
                "expected_revision": cur_rev,
                "reason": "Long key count",
            },
            headers={**h1, "Idempotency-Key": long_key},
        )
        assert pc_long_replay.status_code == 200
        assert pc_long_replay.json() == {**pc_long.json(), "replayed": True}

        # 4. Zero-difference physical count writes no movement row and replays cleanly.
        zero_rev = pc_long.json()["resource"]["inventory_revision"]
        before_zero = _inventory_effects(pg_engine, cons1_id)
        zero_key = f"pc-zero-{suffix}"
        pc_zero = c1.post(
            f"/api/v1/inventory/resources/{cons1_id}/physical-counts",
            json={
                "counted_quantity": "10.000",
                "expected_revision": zero_rev,
                "reason": "Zero diff",
            },
            headers={**h1, "Idempotency-Key": zero_key},
        )
        assert pc_zero.status_code == 200
        assert pc_zero.json()["movement"] is None
        assert pc_zero.json()["no_change"] is True
        after_zero = _inventory_effects(pg_engine, cons1_id)
        assert after_zero[:3] == before_zero[:3]
        assert after_zero[-2:] == (before_zero[-2] + 1, before_zero[-1] + 1)
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(
                delete(RolePermission).where(RolePermission.role_id.in_(role_ids))
            )
            if created_perm_ids:
                cl.execute(
                    delete(Permission).where(Permission.id.in_(created_perm_ids))
                )
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()


def test_w11_operation_outcome_recovery(
    rt_engine: Engine,
    pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prepared Phase 4.5.2A PostgreSQL regression (NOT executed during Phase 4.5.2A).

    Covers committed recovery for all 5 durable operations, unknown outcome,
    cross-actor isolation, R/M revocation, cross-target 409, historical unscoped,
    12-char, and ambiguous evidence, long-key durable recovery, deactivation and
    retirement recovery, deterministic concurrent uncommitted -> committed transition,
    rolled-back operation remaining unknown, and zero side effects from recovery.
    """
    from threading import Event

    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        mgr_role = Role(name=f"w11_mgr_{suffix}")
        db.add(mgr_role)
        db.flush()
        role_ids.append(mgr_role.id)
        db.add_all(
            [
                RolePermission(role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(
                    role_id=mgr_role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id
                ),
            ]
        )
        pw_hash = hash_password(password)
        u1 = User(
            full_name="W11 Actor One",
            email=f"w11-u1-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        u2 = User(
            full_name="W11 Actor Two",
            email=f"w11-u2-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([u1, u2])
        db.flush()
        user_ids.extend([u1.id, u2.id])
        db.add_all(
            [
                UserRole(user_id=u1.id, role_id=mgr_role.id),
                UserRole(user_id=u2.id, role_id=mgr_role.id),
            ]
        )
        cat = Category(name=f"W11 Cat {suffix}", slug=f"w11-{suffix}")
        db.add(cat)
        db.flush()
        cons = Resource(
            category_id=cat.id,
            sku=f"W11-C1-{suffix}",
            name="W11 Consumable",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            low_stock_threshold=Decimal("1.000"),
        )
        other_cons = Resource(
            category_id=cat.id,
            sku=f"W11-C2-{suffix}",
            name="W11 Other",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            low_stock_threshold=Decimal("1.000"),
        )
        machine = Resource(
            category_id=cat.id,
            sku=f"W11-M1-{suffix}",
            name="W11 Machine",
            resource_type="asset",
            usage_mode="onsite_only",
            unit_of_measure="unit",
            low_stock_threshold=Decimal(1),
        )
        db.add_all([cons, other_cons, machine])
        db.commit()
        cons_id, other_cons_id, machine_id = cons.id, other_cons.id, machine.id
        mgr_role_id = mgr_role.id
        read_perm_id = perm_map[PERM_INVENTORY_READ].id
        manage_perm_id = perm_map[PERM_INVENTORY_MANAGE].id

    try:
        c1 = _make_client(rt_engine)
        c2 = _make_client(rt_engine)
        h1 = _login(c1, f"w11-u1-{suffix}@example.edu", password)
        h2 = _login(c2, f"w11-u2-{suffix}@example.edu", password)
        k = f"w11-k-{suffix}"
        kh1 = {**h1, "Idempotency-Key": k}

        def _lookup(client, headers, op, target_id, key):
            return client.get(
                f"/api/v1/inventory/operations/{op}/outcome",
                params={"target_id": str(target_id)},
                headers={**headers, "Idempotency-Key": key},
            )

        # 1. Execute all 5 durable operations and recover exact committed snapshots.
        rcpt = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "4.000", "reason": "W11 rcpt"},
            headers=kh1,
        )
        assert rcpt.status_code == 201
        adj = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/adjustments",
            json={"movement_type": "admin_correction", "quantity_delta": "1.000", "reason": "adj"},
            headers=kh1,
        )
        assert adj.status_code == 201
        pc = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/physical-counts",
            json={
                "counted_quantity": "6.000",
                "expected_revision": adj.json()["resource"]["inventory_revision"],
                "reason": "count",
            },
            headers=kh1,
        )
        assert pc.status_code == 201
        reg = c1.post(
            f"/api/v1/inventory/resources/{machine_id}/assets",
            json={"asset_tag": f"W11-{suffix}", "reason": "reg"},
            headers=kh1,
        )
        assert reg.status_code == 201
        asset_id = uuid.UUID(reg.json()["asset"]["id"])
        ret = c1.post(
            f"/api/v1/inventory/assets/{asset_id}/retire",
            json={"reason": "retire"},
            headers=kh1,
        )
        assert ret.status_code == 200

        before_effects = _inventory_effects(pg_engine, cons_id)
        for op, tgt_type, tgt_id, resp in (
            ("stock_receipt", "resource", cons_id, rcpt),
            ("stock_adjustment", "resource", cons_id, adj),
            ("physical_count", "resource", cons_id, pc),
            ("asset_register", "resource", machine_id, reg),
            ("asset_retire", "resource_asset", asset_id, ret),
        ):
            rec = _lookup(c1, h1, op, tgt_id, k)
            assert rec.status_code == 200
            assert rec.headers.get("cache-control") == "no-store"
            assert rec.json() == {
                "operation": op,
                "outcome": "committed",
                "target_type": tgt_type,
                "target_id": str(tgt_id),
                "original_status": resp.status_code,
                "original_response": resp.json(),
            }
            # Cross-actor sees unknown (zero leak).
            other = _lookup(c2, h2, op, tgt_id, k)
            assert other.status_code == 200
            assert other.json()["outcome"] == "unknown"

        # Cross-target returns 409 without disclosing real target or snapshot.
        mismatch = _lookup(c1, h1, "stock_receipt", other_cons_id, k)
        assert mismatch.status_code == 409
        assert mismatch.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert str(cons_id) not in mismatch.text

        # Recovery caused zero inventory/revision/movement/audit/idempotency side effects.
        assert _inventory_effects(pg_engine, cons_id) == before_effects

        # 2. Missing key returns unknown.
        miss = _lookup(c1, h1, "stock_receipt", cons_id, f"missing-{suffix}")
        assert miss.status_code == 200
        assert miss.json()["outcome"] == "unknown"

        # 3. Historical unscoped, 12-char, and ambiguous ledger evidence.
        for label, key_fmt in (
            ("unscoped", "stock_receipt:{key}"),
            ("short12", f"stock_receipt:{user_ids[0].hex[:12]}:{{key}}"),
        ):
            lk = f"w11-{label}-{suffix}"
            r = c1.post(
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                json={"quantity": "1.000", "reason": label},
                headers={**h1, "Idempotency-Key": lk},
            )
            assert r.status_code == 201
            with Session(pg_engine) as db:
                mv = db.get(InventoryMovement, uuid.UUID(r.json()["movement"]["id"]))
                mv.idempotency_key = key_fmt.format(key=lk)
                db.execute(
                    delete(IdempotencyRecord).where(
                        IdempotencyRecord.actor_id == user_ids[0],
                        IdempotencyRecord.idempotency_key == lk,
                    )
                )
                db.commit()
            leg_resp = _lookup(c1, h1, "stock_receipt", cons_id, lk)
            assert leg_resp.status_code == 200
            assert leg_resp.json()["outcome"] == "legacy_reconciliation_required"
            assert leg_resp.json()["original_response"] is None

        # 3b. Ambiguous historical evidence (two distinct candidate movement rows, no durable row).
        amb_k = f"w11-amb-{suffix}"
        amb_r1 = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "amb-1"},
            headers={**h1, "Idempotency-Key": f"{amb_k}-1"},
        )
        amb_r2 = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "amb-2"},
            headers={**h1, "Idempotency-Key": f"{amb_k}-2"},
        )
        assert amb_r1.status_code == 201 and amb_r2.status_code == 201
        with Session(pg_engine) as db:
            db.get(
                InventoryMovement, uuid.UUID(amb_r1.json()["movement"]["id"])
            ).idempotency_key = f"stock_receipt:{amb_k}"
            db.get(
                InventoryMovement, uuid.UUID(amb_r2.json()["movement"]["id"])
            ).idempotency_key = f"stock_receipt:{user_ids[0].hex[:12]}:{amb_k}"
            db.execute(
                delete(IdempotencyRecord).where(
                    IdempotencyRecord.actor_id == user_ids[0],
                    IdempotencyRecord.idempotency_key.in_([f"{amb_k}-1", f"{amb_k}-2"]),
                )
            )
            db.commit()
        before_amb = _inventory_effects(pg_engine, cons_id)
        amb_resp = _lookup(c1, h1, "stock_receipt", cons_id, amb_k)
        assert amb_resp.status_code == 200
        assert amb_resp.headers.get("cache-control") == "no-store"
        assert amb_resp.json() == {
            "operation": "stock_receipt",
            "outcome": "legacy_reconciliation_required",
            "target_type": None,
            "target_id": None,
            "original_status": None,
            "original_response": None,
        }
        assert _inventory_effects(pg_engine, cons_id) == before_amb

        # 4. Long-key physical count durable recovery.
        long_k = ("w11-long-" + uuid.uuid4().hex).ljust(45, "x")
        cur_rev = c1.get(f"/api/v1/inventory/resources/{cons_id}").json()["inventory_revision"]
        pc_long = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/physical-counts",
            json={"counted_quantity": "9.000", "expected_revision": cur_rev, "reason": "long"},
            headers={**h1, "Idempotency-Key": long_k},
        )
        assert pc_long.status_code == 201
        long_rec = _lookup(c1, h1, "physical_count", cons_id, long_k)
        assert long_rec.status_code == 200
        assert long_rec.json()["outcome"] == "committed"
        assert long_rec.json()["original_response"] == pc_long.json()

        # 5. Deterministic concurrent uncommitted -> committed transition using Events.
        conc_k = f"w11-conc-{suffix}"
        entered = Event()
        release = Event()
        orig_store = inventory_api.store_idempotency_record

        def _paused_store(*args, **kwargs):
            orig_store(*args, **kwargs)
            entered.set()
            assert release.wait(timeout=10)

        with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
            patch.setattr(inventory_api, "store_idempotency_record", _paused_store)
            fut = pool.submit(
                c1.post,
                f"/api/v1/inventory/resources/{cons_id}/receipts",
                json={"quantity": "1.000", "reason": "in-flight"},
                headers={**h1, "Idempotency-Key": conc_k},
            )
            try:
                assert entered.wait(timeout=10)
                mid = _lookup(c1, h1, "stock_receipt", cons_id, conc_k)
                assert mid.status_code == 200
                assert mid.json()["outcome"] == "unknown"
            finally:
                release.set()
            done = fut.result(timeout=10)
            assert done.status_code == 201
        after = _lookup(c1, h1, "stock_receipt", cons_id, conc_k)
        assert after.status_code == 200
        assert after.json()["outcome"] == "committed"
        assert after.json()["original_response"] == done.json()

        # 6. Rolled-back mutation remains unknown.
        rb_k = f"w11-rb-{suffix}"

        def _fail_store(*args, **kwargs):
            raise RuntimeError("forced w11 rollback")

        with monkeypatch.context() as patch:
            patch.setattr(inventory_api, "store_idempotency_record", _fail_store)
            with pytest.raises(RuntimeError, match="forced w11 rollback"):
                c1.post(
                    f"/api/v1/inventory/resources/{cons_id}/receipts",
                    json={"quantity": "1.000", "reason": "rollback"},
                    headers={**h1, "Idempotency-Key": rb_k},
                )
        rb_rec = _lookup(c1, h1, "stock_receipt", cons_id, rb_k)
        assert rb_rec.status_code == 200
        assert rb_rec.json()["outcome"] == "unknown"

        # 7. Deactivated resource recovery remains committed.
        assert c1.post(f"/api/v1/inventory/resources/{cons_id}/deactivate", headers=h1).status_code == 200
        deact_rec = _lookup(c1, h1, "stock_receipt", cons_id, k)
        assert deact_rec.status_code == 200
        assert deact_rec.json()["outcome"] == "committed"

        # 8. Separate manage and read revocation return 403; restoration restores 200 committed.
        # Also verify CSRF/Origin rejections on real mutation route produce zero business effects.
        before_sec = _inventory_effects(pg_engine, cons_id)
        no_csrf = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "missing csrf"},
            headers={"Origin": "http://localhost:5173", "Idempotency-Key": f"nocsrf-{suffix}"},
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["code"] == "CSRF_INVALID"
        bad_csrf = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "bad csrf"},
            headers={
                "Origin": "http://localhost:5173",
                "X-CSRF-Token": "invalid-token",
                "Idempotency-Key": f"badcsrf-{suffix}",
            },
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["code"] == "CSRF_INVALID"
        bad_origin = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "bad origin"},
            headers={
                **h1,
                "Origin": "https://evil.example",
                "Idempotency-Key": f"badorigin-{suffix}",
            },
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["code"] == "ORIGIN_REJECTED"
        assert _inventory_effects(pg_engine, cons_id) == before_sec

        invalid_body_without_csrf = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "invalid", "reason": "CSRF precedes field validation"},
            headers={"Origin": "http://localhost:5173", "Idempotency-Key": f"bad-body-{suffix}"},
        )
        assert invalid_body_without_csrf.status_code == 403
        assert invalid_body_without_csrf.json()["code"] == "CSRF_INVALID"
        assert _inventory_effects(pg_engine, cons_id) == before_sec

        # Overlapping precedence: missing auth + bad Origin -> 401; bad Origin + bad CSRF -> 403 ORIGIN_REJECTED.
        unauth_client = _make_client(rt_engine)
        unauth_bad_origin = unauth_client.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "unauth"},
            headers={"Origin": "https://evil.example", "Idempotency-Key": f"u-{suffix}"},
        )
        assert unauth_bad_origin.status_code == 401
        origin_and_csrf = c1.post(
            f"/api/v1/inventory/resources/{cons_id}/receipts",
            json={"quantity": "1.000", "reason": "both bad"},
            headers={
                "Origin": "https://evil.example",
                "X-CSRF-Token": "invalid-token",
                "Idempotency-Key": f"oc-{suffix}",
            },
        )
        assert origin_and_csrf.status_code == 403
        assert origin_and_csrf.json()["code"] == "ORIGIN_REJECTED"
        assert _inventory_effects(pg_engine, cons_id) == before_sec

        with Session(pg_engine) as db:
            db.execute(
                delete(RolePermission).where(
                    RolePermission.role_id == mgr_role_id,
                    RolePermission.permission_id == manage_perm_id,
                )
            )
            db.commit()
        denied_manage = _lookup(c1, h1, "stock_receipt", cons_id, k)
        assert denied_manage.status_code == 403
        assert denied_manage.json()["code"] == "PERMISSION_DENIED"

        with Session(pg_engine) as db:
            db.add(RolePermission(role_id=mgr_role_id, permission_id=manage_perm_id))
            db.execute(
                delete(RolePermission).where(
                    RolePermission.role_id == mgr_role_id,
                    RolePermission.permission_id == read_perm_id,
                )
            )
            db.commit()
        denied_read = _lookup(c1, h1, "stock_receipt", cons_id, k)
        assert denied_read.status_code == 403
        assert denied_read.json()["code"] == "PERMISSION_DENIED"

        with Session(pg_engine) as db:
            db.add(RolePermission(role_id=mgr_role_id, permission_id=read_perm_id))
            db.commit()
        restored = _lookup(c1, h1, "stock_receipt", cons_id, k)
        assert restored.status_code == 200
        assert restored.json()["outcome"] == "committed"
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()


def _business_state_snapshot(pg_engine: Engine, resource_id: uuid.UUID) -> tuple:
    """Capture exact persisted inventory counters, ledger, business audits, and durable rows.

    Excludes ``auth.*`` audit rows so session/authentication bookkeeping stays separate
    from inventory business effects.
    """
    with Session(pg_engine) as db:
        res = db.get(Resource, resource_id)
        assert res is not None
        counters = (
            res.on_hand_qty,
            res.reserved_qty,
            res.allocated_qty,
            res.unavailable_qty,
            int(res.inventory_revision),
        )
        movements = tuple(
            db.execute(
                select(
                    InventoryMovement.id,
                    InventoryMovement.resource_id,
                    InventoryMovement.asset_id,
                    InventoryMovement.movement_type,
                    InventoryMovement.quantity,
                    InventoryMovement.on_hand_before,
                    InventoryMovement.on_hand_after,
                    InventoryMovement.reserved_before,
                    InventoryMovement.reserved_after,
                    InventoryMovement.allocated_before,
                    InventoryMovement.allocated_after,
                    InventoryMovement.unavailable_before,
                    InventoryMovement.unavailable_after,
                    InventoryMovement.actor_id,
                    InventoryMovement.reason,
                    InventoryMovement.reference_type,
                    InventoryMovement.reference_id,
                )
                .where(InventoryMovement.resource_id == resource_id)
                .order_by(InventoryMovement.created_at.asc(), InventoryMovement.id.asc())
            ).all()
        )
        audits = tuple(
            db.execute(
                select(
                    AuditLog.id,
                    AuditLog.actor_id,
                    AuditLog.action,
                    AuditLog.entity_type,
                    AuditLog.entity_id,
                    AuditLog.before_data,
                    AuditLog.after_data,
                    AuditLog.reason,
                )
                .where(~AuditLog.action.startswith("auth."))
                .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        durable = tuple(
            db.execute(
                select(
                    IdempotencyRecord.id,
                    IdempotencyRecord.actor_id,
                    IdempotencyRecord.operation,
                    IdempotencyRecord.target_type,
                    IdempotencyRecord.target_id,
                    IdempotencyRecord.idempotency_key,
                    IdempotencyRecord.request_hash,
                    IdempotencyRecord.response_status,
                    IdempotencyRecord.response_body,
                    IdempotencyRecord.expires_at,
                ).order_by(IdempotencyRecord.created_at.asc(), IdempotencyRecord.id.asc())
            ).all()
        )
        return (counters, movements, audits, durable)


def _to_arabic_indic(rev: int) -> str:
    return "\u0660\u0660" + str(rev).translate(str.maketrans("0123456789", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"))


def test_phase_4_8_3i_revision_acceptance_matrix(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3I PostgreSQL acceptance for Phase 4.8.3D revision validation & replay."""
    import sys

    max_rev = (1 << 63) - 1
    over_max = str(max_rev + 1)
    over_limit = "9" * (sys.get_int_max_str_digits() + 1)
    superscript = "\u00b2"
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        role = Role(name=f"rev_accept_mgr_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        db.add_all(
            [
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id),
            ]
        )
        user = User(
            full_name="Revision Acceptance Admin",
            email=f"rev-acc-{suffix}@example.edu",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(user)
        db.flush()
        user_ids.append(user.id)
        db.add(UserRole(user_id=user.id, role_id=role.id))

        cat = Category(name=f"Rev Cat {suffix}", slug=f"rev-cat-{suffix}")
        db.add(cat)
        db.flush()
        cons = Resource(
            category_id=cat.id,
            sku=f"REV-C1-{suffix}",
            name="Revision Test Consumable",
            resource_type="consumable",
            usage_mode="take_away",
            unit_of_measure="kg",
            on_hand_qty=Decimal(0),
            reserved_qty=Decimal(0),
            allocated_qty=Decimal(0),
            unavailable_qty=Decimal(0),
            low_stock_threshold=Decimal(0),
            requires_approval=True,
            is_active=True,
        )
        db.add(cons)
        db.commit()
        cons_id = cons.id

    try:
        client = _make_client(rt_engine)
        headers = _login(client, f"rev-acc-{suffix}@example.edu", password)
        base = "/api/v1/inventory"

        def _post(path: str, body: dict, key: str):
            return client.post(
                f"{base}/resources/{cons_id}/{path}",
                json=body,
                headers={**headers, "Idempotency-Key": key},
            )

        def _outcome(operation: str, key: str):
            resp = client.get(
                f"{base}/operations/{operation}/outcome",
                params={"target_id": str(cons_id)},
                headers={**headers, "Idempotency-Key": key},
            )
            assert resp.status_code == 200, resp.text
            assert resp.headers.get("cache-control") == "no-store"
            return resp.json()

        def _advance(label: str) -> tuple:
            adv_resp = _post(
                "receipts",
                {"quantity": "0.500", "reason": f"Advance after {label}"},
                f"adv-{label}-{suffix}",
            )
            assert adv_resp.status_code == 201, adv_resp.text
            return _business_state_snapshot(pg_engine, cons_id)

        # Seed initial revision=1 via a valid receipt so "0" is a valid stale revision.
        seed_resp = _post(
            "receipts",
            {"quantity": "1.000", "reason": "Seed revision 1"},
            f"seed-{suffix}",
        )
        assert seed_resp.status_code == 201, seed_resp.text
        assert seed_resp.json()["resource"]["inventory_revision"] == "1"

        routes = [
            (
                "stock_receipt",
                "receipts",
                {"quantity": "2.000", "reason": "Rev accept receipt"},
            ),
            (
                "stock_adjustment",
                "adjustments",
                {
                    "movement_type": "admin_correction",
                    "quantity_delta": "1.000",
                    "reason": "Rev accept adjust",
                },
            ),
            (
                "physical_count",
                "physical-counts",
                {"counted_quantity": "9.000", "reason": "Rev accept count"},
            ),
        ]

        # A. Invalid revisions (3 routes x 3 invalid forms = 9 scenarios)
        for op_name, path, base_body in routes:
            for tag, bad_rev in (
                ("super", superscript),
                ("overlimit", over_limit),
                ("bigint_plus_1", over_max),
            ):
                key = f"bad-{op_name}-{tag}-{suffix}"
                before = _business_state_snapshot(pg_engine, cons_id)
                resp = _post(path, {**base_body, "expected_revision": bad_rev}, key)
                assert resp.status_code == 422, f"{op_name}/{tag}: {resp.text}"
                assert resp.json()["code"] == "VALIDATION_ERROR"
                assert _business_state_snapshot(pg_engine, cons_id) == before
                out = _outcome(op_name, key)
                assert out == {
                    "operation": op_name,
                    "outcome": "unknown",
                    "target_type": None,
                    "target_id": None,
                    "original_status": None,
                    "original_response": None,
                }

        # B. Valid stale revisions (3 routes x 2 stale forms = 6 scenarios)
        for op_name, path, base_body in routes:
            for tag, stale_rev in (("lower", "0"), ("bigint_max", str(max_rev))):
                key = f"stale-{op_name}-{tag}-{suffix}"
                before = _business_state_snapshot(pg_engine, cons_id)
                resp = _post(path, {**base_body, "expected_revision": stale_rev}, key)
                assert resp.status_code == 409, f"{op_name}/{tag}: {resp.text}"
                assert resp.json()["code"] == "STALE_INVENTORY_REVISION"
                assert _business_state_snapshot(pg_engine, cons_id) == before
                out = _outcome(op_name, key)
                assert out == {
                    "operation": op_name,
                    "outcome": "unknown",
                    "target_type": None,
                    "target_id": None,
                    "original_status": None,
                    "original_response": None,
                }

        # C. Committed replay across all 3 routes after advancing revision
        for op_name, path, base_body in routes:
            cur_snap = _business_state_snapshot(pg_engine, cons_id)
            orig_rev = cur_snap[0][4]
            body = {**base_body, "expected_revision": str(orig_rev)}
            if op_name == "physical_count":
                body["counted_quantity"] = f"{cur_snap[0][0] + Decimal('1.000'):.3f}"
            key = f"commit-{op_name}-{suffix}"

            orig_resp = _post(path, body, key)
            assert orig_resp.status_code == 201, f"{op_name}: {orig_resp.text}"
            orig_json = orig_resp.json()
            assert orig_json["replayed"] is False
            assert orig_json["resource"]["inventory_revision"] == str(orig_rev + 1)

            out_before = _outcome(op_name, key)
            assert out_before == {
                "operation": op_name,
                "outcome": "committed",
                "target_type": "resource",
                "target_id": str(cons_id),
                "original_status": 201,
                "original_response": orig_json,
            }

            after_advance = _advance(op_name)
            assert after_advance[0][4] > orig_rev + 1

            # Replay with equivalent padded ASCII revision (now stale)
            padded_rev = f"  000{orig_rev} "
            replay_ascii = _post(path, {**body, "expected_revision": padded_rev}, key)
            assert replay_ascii.status_code == 200, replay_ascii.text
            assert replay_ascii.json() == {**orig_json, "replayed": True}
            assert _business_state_snapshot(pg_engine, cons_id) == after_advance

            # Replay with equivalent supported Unicode decimal revision (now stale)
            unicode_rev = _to_arabic_indic(orig_rev)
            replay_uni = _post(path, {**body, "expected_revision": unicode_rev}, key)
            assert replay_uni.status_code == 200, replay_uni.text
            assert replay_uni.json() == {**orig_json, "replayed": True}
            assert _business_state_snapshot(pg_engine, cons_id) == after_advance

            out_after = _outcome(op_name, key)
            assert out_after == out_before

        # D. Zero-difference physical count & replay after subsequent resource advance
        before_zero = _business_state_snapshot(pg_engine, cons_id)
        zero_qty = f"{before_zero[0][0]:.3f}"
        zero_rev = before_zero[0][4]
        zero_key = f"zero-count-{suffix}"
        zero_body = {
            "counted_quantity": zero_qty,
            "expected_revision": str(zero_rev),
            "reason": "Rev accept zero count",
        }

        zero_resp = _post("physical-counts", zero_body, zero_key)
        assert zero_resp.status_code == 200, zero_resp.text
        zero_json = zero_resp.json()
        assert zero_json["no_change"] is True
        assert zero_json["movement"] is None
        assert zero_json["replayed"] is False
        assert zero_json["resource"]["inventory_revision"] == str(zero_rev)

        after_zero = _business_state_snapshot(pg_engine, cons_id)
        assert after_zero[0] == before_zero[0]  # no counter or revision change
        assert after_zero[1] == before_zero[1]  # no movement created
        assert len(after_zero[2]) == len(before_zero[2]) + 1
        new_audit = after_zero[2][-1]
        assert new_audit[2] == "inventory.physical_count_verified"
        assert new_audit[6]["no_change"] is True
        assert new_audit[6]["reason"] == "Rev accept zero count"
        assert new_audit[7] == "Rev accept zero count"
        assert len(after_zero[3]) == len(before_zero[3]) + 1
        assert after_zero[3][-1][7] == 200
        assert after_zero[3][-1][8] == zero_json
        assert after_zero[3][-1][9] is None  # expires_at stays None

        zero_out = _outcome("physical_count", zero_key)
        assert zero_out == {
            "operation": "physical_count",
            "outcome": "committed",
            "target_type": "resource",
            "target_id": str(cons_id),
            "original_status": 200,
            "original_response": zero_json,
        }

        after_zero_advance = _advance("zero-count")
        assert after_zero_advance[0][4] == zero_rev + 1

        zero_replay_ascii = _post(
            "physical-counts",
            {**zero_body, "expected_revision": f"  000{zero_rev} "},
            zero_key,
        )
        assert zero_replay_ascii.status_code == 200, zero_replay_ascii.text
        assert zero_replay_ascii.json() == {**zero_json, "replayed": True}
        assert _business_state_snapshot(pg_engine, cons_id) == after_zero_advance

        zero_replay_uni = _post(
            "physical-counts",
            {**zero_body, "expected_revision": _to_arabic_indic(zero_rev)},
            zero_key,
        )
        assert zero_replay_uni.status_code == 200, zero_replay_uni.text
        assert zero_replay_uni.json() == {**zero_json, "replayed": True}
        assert _business_state_snapshot(pg_engine, cons_id) == after_zero_advance

        assert _outcome("physical_count", zero_key) == zero_out
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()


def _full_aggregate_snapshot(pg_engine: Engine, resource_id: uuid.UUID) -> tuple:
    """Capture complete resource counters, asset rows, ledger, non-auth audits, and durable rows."""
    from sqlalchemy import inspect as sa_inspect

    with Session(pg_engine) as db:
        res = db.get(Resource, resource_id)
        assert res is not None
        counters = (
            res.on_hand_qty,
            res.reserved_qty,
            res.allocated_qty,
            res.unavailable_qty,
            int(res.inventory_revision),
            res.is_active,
        )
        asset_cols = [getattr(ResourceAsset, attr.key) for attr in sa_inspect(ResourceAsset).column_attrs]
        assets = tuple(
            db.execute(
                select(*asset_cols)
                .where(ResourceAsset.resource_id == resource_id)
                .order_by(ResourceAsset.id.asc())
            ).all()
        )
        mv_cols = [
            getattr(InventoryMovement, attr.key) for attr in sa_inspect(InventoryMovement).column_attrs
        ]
        movements = tuple(
            db.execute(
                select(*mv_cols)
                .where(InventoryMovement.resource_id == resource_id)
                .order_by(InventoryMovement.created_at.asc(), InventoryMovement.id.asc())
            ).all()
        )
        audits = tuple(
            db.execute(
                select(
                    AuditLog.id,
                    AuditLog.actor_id,
                    AuditLog.action,
                    AuditLog.entity_type,
                    AuditLog.entity_id,
                    AuditLog.before_data,
                    AuditLog.after_data,
                    AuditLog.reason,
                )
                .where(~AuditLog.action.startswith("auth."))
                .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            ).all()
        )
        durable = tuple(
            db.execute(
                select(
                    IdempotencyRecord.id,
                    IdempotencyRecord.actor_id,
                    IdempotencyRecord.operation,
                    IdempotencyRecord.target_type,
                    IdempotencyRecord.target_id,
                    IdempotencyRecord.idempotency_key,
                    IdempotencyRecord.request_hash,
                    IdempotencyRecord.response_status,
                    IdempotencyRecord.response_body,
                    IdempotencyRecord.expires_at,
                ).order_by(IdempotencyRecord.created_at.asc(), IdempotencyRecord.id.asc())
            ).all()
        )
        return (counters, assets, movements, audits, durable)


def test_phase_4_8_3l_a_nonconsumable_aggregate_policy_matrix(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-A PostgreSQL matrix for non-consumable aggregate rejection & precedence."""
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []

    resource_specs: list[tuple[str, str, bool, uuid.UUID]] = []
    asset_configs = (
        ("available", "good"),
        ("allocated", "good"),
        ("damaged", "damaged"),
        ("maintenance", "unusable"),
        ("retired", "fair"),
        ("reserved", "new"),
    )

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        role = Role(name=f"p483la_mat_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        db.add_all(
            [
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id),
            ]
        )
        user = User(
            full_name="Matrix Admin",
            email=f"p483la-mat-{suffix}@example.edu",
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(user)
        db.flush()
        user_ids.append(user.id)
        db.add(UserRole(user_id=user.id, role_id=role.id))

        cat = Category(name=f"LA Mat Cat {suffix}", slug=f"la-mat-{suffix}")
        db.add(cat)
        db.flush()

        idx = 0
        for rtype in ("asset", "reusable_tool"):
            for mode in ("take_away", "onsite_only", "both"):
                for is_active in (True, False):
                    res = Resource(
                        category_id=cat.id,
                        sku=f"LA-{rtype[:1].upper()}{mode[:1].upper()}{int(is_active)}-{idx}-{suffix}",
                        name=f"NonCons {rtype} {mode} {is_active}",
                        resource_type=rtype,
                        usage_mode=mode,
                        unit_of_measure="unit",
                        on_hand_qty=Decimal(10),
                        reserved_qty=Decimal(1),
                        allocated_qty=Decimal(0),
                        unavailable_qty=Decimal(1),
                        low_stock_threshold=Decimal(1),
                        inventory_revision=4,
                        is_active=is_active,
                    )
                    db.add(res)
                    db.flush()
                    a_status, a_cond = asset_configs[idx % len(asset_configs)]
                    bookable = (
                        mode in ("onsite_only", "both")
                        and a_cond not in ("damaged", "unusable")
                        and a_status != "retired"
                    )
                    db.add(
                        ResourceAsset(
                            resource_id=res.id,
                            resource_type=rtype,
                            usage_mode=mode,
                            asset_tag=f"LA-TAG-{idx}-{suffix}",
                            serial_number=f"LA-SN-{idx}-{suffix}",
                            status=a_status,
                            condition=a_cond,
                            is_bookable=bookable,
                            max_booking_duration_minutes=60 if bookable else None,
                            notes=f"Config {a_status}/{a_cond}",
                        )
                    )
                    resource_specs.append((rtype, mode, is_active, res.id))
                    idx += 1
        db.commit()

    operations = (
        ("receipt", "stock_receipt", "receipts", {"quantity": "1", "reason": "Matrix op"}),
        (
            "consumable_adjustment",
            "stock_adjustment",
            "adjustments",
            {
                "movement_type": "consumable_adjustment",
                "quantity_delta": "1",
                "reason": "Matrix op",
            },
        ),
        (
            "admin_correction_pos",
            "stock_adjustment",
            "adjustments",
            {
                "movement_type": "admin_correction",
                "quantity_delta": "1",
                "reason": "Matrix op",
            },
        ),
        (
            "admin_correction_neg",
            "stock_adjustment",
            "adjustments",
            {
                "movement_type": "admin_correction",
                "quantity_delta": "-1",
                "reason": "Matrix op",
            },
        ),
        (
            "loss_write_off",
            "stock_adjustment",
            "adjustments",
            {
                "movement_type": "loss_write_off",
                "quantity_delta": "-1",
                "reason": "Matrix op",
            },
        ),
        (
            "physical_count_changed",
            "physical_count",
            "physical-counts",
            {"counted_quantity": "11", "reason": "Matrix op"},
        ),
        (
            "physical_count_zero",
            "physical_count",
            "physical-counts",
            {"counted_quantity": "10", "reason": "Matrix op"},
        ),
    )

    try:
        client = _make_client(rt_engine)
        headers = _login(client, f"p483la-mat-{suffix}@example.edu", password)
        base = "/api/v1/inventory"

        def _assert_unknown(operation: str, target_id: uuid.UUID, key: str) -> None:
            out = client.get(
                f"{base}/operations/{operation}/outcome",
                params={"target_id": str(target_id)},
                headers={**headers, "Idempotency-Key": key},
            )
            assert out.status_code == 200, out.text
            assert out.headers.get("cache-control") == "no-store"
            assert out.json() == {
                "operation": operation,
                "outcome": "unknown",
                "target_type": None,
                "target_id": None,
                "original_status": None,
                "original_response": None,
            }

        # 1. Full matrix: 2 types x 3 usage modes x 2 active states x 7 operations = 84 scenarios.
        for rtype, mode, is_active, res_id in resource_specs:
            for op_label, op_name, route, body in operations:
                key = f"mat-{rtype[:1]}-{mode[:1]}-{int(is_active)}-{op_label}-{suffix}"
                before = _full_aggregate_snapshot(pg_engine, res_id)
                resp = client.post(
                    f"{base}/resources/{res_id}/{route}",
                    json={**body, "expected_revision": "4"},
                    headers={**headers, "Idempotency-Key": key},
                )
                if not is_active and op_label in ("receipt", "consumable_adjustment"):
                    assert resp.status_code == 409, f"{rtype}/{mode}/{is_active}/{op_label}: {resp.text}"
                    assert resp.json()["code"] == "INACTIVE_RESOURCE"
                else:
                    assert resp.status_code == 422, f"{rtype}/{mode}/{is_active}/{op_label}: {resp.text}"
                    assert resp.json()["code"] == "VALIDATION_ERROR"
                    assert "Aggregate inventory operations" in resp.json()["detail"]
                assert _full_aggregate_snapshot(pg_engine, res_id) == before
                _assert_unknown(op_name, res_id, key)

        # 2. Stale-revision & inactive precedence: 2 types x 2 active states x 7 ops = 28 scenarios.
        prec_targets = [
            spec for spec in resource_specs if spec[1] == "take_away"
        ]
        for rtype, _mode, is_active, res_id in prec_targets:
            for op_label, op_name, route, body in operations:
                key = f"st-{rtype[:1]}-{int(is_active)}-{op_label}-{suffix}"
                before = _full_aggregate_snapshot(pg_engine, res_id)
                resp = client.post(
                    f"{base}/resources/{res_id}/{route}",
                    json={**body, "expected_revision": "3"},
                    headers={**headers, "Idempotency-Key": key},
                )
                expected_code = (
                    "INACTIVE_RESOURCE"
                    if not is_active and op_label in ("receipt", "consumable_adjustment")
                    else "STALE_INVENTORY_REVISION"
                )
                assert resp.status_code == 409, f"{rtype}/{is_active}/{op_label}: {resp.text}"
                assert resp.json()["code"] == expected_code
                assert _full_aggregate_snapshot(pg_engine, res_id) == before
                _assert_unknown(op_name, res_id, key)

            # 3. Fractional non-consumable physical count with stale revision:
            # existing integer check precedes stale-revision and aggregate guard.
            frac_key = f"frac-{rtype[:1]}-{int(is_active)}-{suffix}"
            before_frac = _full_aggregate_snapshot(pg_engine, res_id)
            frac_resp = client.post(
                f"{base}/resources/{res_id}/physical-counts",
                json={"counted_quantity": "10.5", "expected_revision": "3", "reason": "Frac stale"},
                headers={**headers, "Idempotency-Key": frac_key},
            )
            assert frac_resp.status_code == 422, frac_resp.text
            assert frac_resp.json()["code"] == "VALIDATION_ERROR"
            assert "integer counted_quantity" in frac_resp.json()["detail"]
            assert _full_aggregate_snapshot(pg_engine, res_id) == before_frac
            _assert_unknown("physical_count", res_id, frac_key)

            # 4. Existing input validation precedes aggregate guard.
            for bad_label, op_name, route, bad_body in (
                ("zero_rcpt", "stock_receipt", "receipts", {"quantity": "0", "reason": "Bad"}),
                (
                    "pos_loss",
                    "stock_adjustment",
                    "adjustments",
                    {
                        "movement_type": "loss_write_off",
                        "quantity_delta": "1",
                        "reason": "Bad",
                    },
                ),
            ):
                in_key = f"in-{bad_label}-{rtype[:1]}-{int(is_active)}-{suffix}"
                before_in = _full_aggregate_snapshot(pg_engine, res_id)
                in_resp = client.post(
                    f"{base}/resources/{res_id}/{route}",
                    json=bad_body,
                    headers={**headers, "Idempotency-Key": in_key},
                )
                assert in_resp.status_code == 422, in_resp.text
                assert in_resp.json()["code"] == "VALIDATION_ERROR"
                assert "Aggregate inventory operations" not in str(in_resp.json().get("detail"))
                assert _full_aggregate_snapshot(pg_engine, res_id) == before_in
                _assert_unknown(op_name, res_id, in_key)
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()


def test_phase_4_8_3l_a_historical_nonconsumable_recovery_and_legacy(
    rt_engine: Engine,
    pg_engine: Engine,
) -> None:
    """Phase 4.8.3L-A PostgreSQL acceptance for historical replay, W11, authz, and legacy barriers."""
    from datetime import UTC, datetime

    from app.schemas.workflows import (
        InventoryMovementResponse,
        InventoryResourceResponse,
        PhysicalCountResponse,
        StockOperationResponse,
    )
    from app.services.idempotency import compute_request_hash

    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"
    now = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    user_ids: list[uuid.UUID] = []
    role_ids: list[uuid.UUID] = []
    created_perm_ids: list[uuid.UUID] = []
    hist_cases: list[dict] = []
    legacy_cases: list[dict] = []

    with Session(pg_engine) as db:
        perm_map: dict[str, Permission] = {}
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            p = db.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
            if p is None:
                p = Permission(code=code)
                db.add(p)
                db.flush()
                created_perm_ids.append(p.id)
            perm_map[code] = p

        role = Role(name=f"p483la_hist_{suffix}")
        db.add(role)
        db.flush()
        role_ids.append(role.id)
        db.add_all(
            [
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_READ].id),
                RolePermission(role_id=role.id, permission_id=perm_map[PERM_INVENTORY_MANAGE].id),
            ]
        )
        pw_hash = hash_password(password)
        u1 = User(
            full_name="Historical Actor One",
            email=f"p483la-u1-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        u2 = User(
            full_name="Historical Actor Two",
            email=f"p483la-u2-{suffix}@example.edu",
            password_hash=pw_hash,
            is_active=True,
        )
        db.add_all([u1, u2])
        db.flush()
        user_ids.extend([u1.id, u2.id])
        db.add_all([UserRole(user_id=u1.id, role_id=role.id), UserRole(user_id=u2.id, role_id=role.id)])

        cat = Category(name=f"LA Hist Cat {suffix}", slug=f"la-hist-{suffix}")
        db.add(cat)
        db.flush()

        def _make_noncons(sku: str, rtype: str, *, active: bool = True) -> Resource:
            r = Resource(
                category_id=cat.id,
                sku=sku,
                name=f"Hist {rtype} {sku}",
                resource_type=rtype,
                usage_mode="take_away",
                unit_of_measure="unit",
                on_hand_qty=Decimal(8),
                reserved_qty=Decimal(0),
                allocated_qty=Decimal(0),
                unavailable_qty=Decimal(0),
                low_stock_threshold=Decimal(1),
                inventory_revision=10,
                is_active=active,
            )
            db.add(r)
            db.flush()
            return r

        def _snap_res(r: Resource, on_hand: int, revision: int) -> InventoryResourceResponse:
            return InventoryResourceResponse(
                id=r.id,
                category_id=r.category_id,
                name=r.name,
                sku=r.sku,
                description=r.description,
                resource_type=r.resource_type,
                usage_mode=r.usage_mode,
                unit_of_measure=r.unit_of_measure,
                location=r.location,
                on_hand_qty=Decimal(on_hand),
                reserved_qty=Decimal(0),
                allocated_qty=Decimal(0),
                unavailable_qty=Decimal(0),
                available_qty=Decimal(on_hand),
                low_stock_threshold=Decimal(1),
                inventory_revision=str(revision),
                requires_approval=True,
                is_active=True,
                created_at=now,
                updated_at=now,
            )

        res_map: dict[str, Resource] = {}
        res_ids: dict[str, uuid.UUID] = {}
        other_map: dict[str, Resource] = {}
        inact_map: dict[str, Resource] = {}
        for rtype in ("asset", "reusable_tool"):
            res = _make_noncons(f"H-{rtype[:1].upper()}-{suffix}", rtype, active=True)
            other = _make_noncons(f"HO-{rtype[:1].upper()}-{suffix}", rtype, active=True)
            inact = _make_noncons(f"HI-{rtype[:1].upper()}-{suffix}", rtype, active=False)
            res_map[rtype] = res
            res_ids[rtype] = res.id
            other_map[rtype] = other
            inact_map[rtype] = inact

            specs = (
                (
                    "stock_receipt",
                    "receipts",
                    "stock_receipt",
                    {"quantity": "1", "expected_revision": "4", "reason": "Historical receipt"},
                    {
                        "resource_id": str(res.id),
                        "quantity": "1.000",
                        "reason": "Historical receipt",
                        "expected_revision": "4",
                        "reference_type": None,
                        "reference_id": None,
                    },
                    4,
                    4,
                    5,
                    201,
                ),
                (
                    "stock_adjustment",
                    "adjustments",
                    "admin_correction",
                    {
                        "movement_type": "admin_correction",
                        "quantity_delta": "-1",
                        "expected_revision": "5",
                        "reason": "Historical adjustment",
                    },
                    {
                        "resource_id": str(res.id),
                        "movement_type": "admin_correction",
                        "quantity_delta": "-1.000",
                        "reason": "Historical adjustment",
                        "expected_revision": "5",
                        "reference_type": None,
                        "reference_id": None,
                    },
                    5,
                    5,
                    4,
                    201,
                ),
                (
                    "physical_count",
                    "physical-counts",
                    "admin_correction",
                    {"counted_quantity": "6", "expected_revision": "6", "reason": "Historical count"},
                    {
                        "resource_id": str(res.id),
                        "counted_quantity": "6.000",
                        "expected_revision": "6",
                        "reason": "Historical count",
                    },
                    6,
                    4,
                    6,
                    201,
                ),
                (
                    "physical_count",
                    "physical-counts",
                    None,
                    {"counted_quantity": "6", "expected_revision": "7", "reason": "Historical zero"},
                    {
                        "resource_id": str(res.id),
                        "counted_quantity": "6.000",
                        "expected_revision": "7",
                        "reason": "Historical zero",
                    },
                    7,
                    6,
                    6,
                    200,
                ),
            )
            for idx, (op, route, mv_type, req_body, canonical, orig_rev, oh_b, oh_a, status_code) in enumerate(specs):
                key = f"hist-{rtype[:1]}-{op}-{idx}-{suffix}"
                mv_resp = None
                if mv_type is not None:
                    ledger_prefix = (
                        f"{mv_type}:physical_count:{u1.id.hex}"
                        if op == "physical_count"
                        else f"{mv_type}:{u1.id.hex}"
                    )
                    mv = InventoryMovement(
                        resource_id=res.id,
                        resource_type=rtype,
                        asset_id=None,
                        movement_type=mv_type,
                        quantity=Decimal(abs(oh_a - oh_b)),
                        on_hand_before=Decimal(oh_b),
                        on_hand_after=Decimal(oh_a),
                        reserved_before=Decimal(0),
                        reserved_after=Decimal(0),
                        allocated_before=Decimal(0),
                        allocated_after=Decimal(0),
                        unavailable_before=Decimal(0),
                        unavailable_after=Decimal(0),
                        actor_id=u1.id,
                        reason=req_body["reason"],
                        idempotency_key=f"{ledger_prefix}:{key}",
                    )
                    db.add(mv)
                    db.flush()
                    mv_resp = InventoryMovementResponse.model_validate(mv)

                after_rev = orig_rev + (1 if mv_resp is not None else 0)
                res_resp = _snap_res(res, oh_a, after_rev)
                if op == "physical_count":
                    resp_obj = PhysicalCountResponse(
                        resource=res_resp,
                        movement=mv_resp,
                        no_change=mv_resp is None,
                        replayed=False,
                    )
                else:
                    resp_obj = StockOperationResponse(
                        resource=res_resp,
                        movement=mv_resp,
                        replayed=False,
                    )
                stored_body = resp_obj.model_dump(mode="json")
                rec = IdempotencyRecord(
                    actor_id=u1.id,
                    operation=op,
                    idempotency_key=key,
                    target_type="resource",
                    target_id=res.id,
                    request_hash=compute_request_hash(canonical),
                    response_status=status_code,
                    response_body=stored_body,
                    expires_at=None,
                )
                db.add(rec)
                db.flush()
                hist_cases.append(
                    {
                        "rtype": rtype,
                        "res_id": res.id,
                        "other_id": other.id,
                        "op": op,
                        "route": route,
                        "key": key,
                        "body": req_body,
                        "orig_rev": orig_rev,
                        "status_code": status_code,
                        "stored_body": stored_body,
                    }
                )

            # Seed legacy ledger-only evidence (NO IdempotencyRecord) across supported key formats.
            leg_specs = (
                (
                    "stock_receipt",
                    "receipts",
                    "stock_receipt",
                    Decimal(1),
                    Decimal(2),
                    {"quantity": "1", "reason": "Legacy receipt"},
                    "stock_receipt:{key}",
                    res,
                ),
                (
                    "stock_receipt",
                    "receipts",
                    "stock_receipt",
                    Decimal(1),
                    Decimal(2),
                    {"quantity": "1", "reason": "Legacy receipt 12"},
                    f"stock_receipt:{u1.id.hex[:12]}:{{key}}",
                    inact,
                ),
                (
                    "stock_receipt",
                    "receipts",
                    "stock_receipt",
                    Decimal(1),
                    Decimal(2),
                    {"quantity": "1", "reason": "Legacy receipt full"},
                    f"stock_receipt:{u1.id.hex}:{{key}}",
                    res,
                ),
                (
                    "stock_adjustment",
                    "adjustments",
                    "admin_correction",
                    Decimal(1),
                    Decimal(2),
                    {
                        "movement_type": "admin_correction",
                        "quantity_delta": "1",
                        "reason": "Legacy adj unscoped",
                    },
                    "admin_correction:{key}",
                    res,
                ),
                (
                    "stock_adjustment",
                    "adjustments",
                    "admin_correction",
                    Decimal(1),
                    Decimal(2),
                    {
                        "movement_type": "admin_correction",
                        "quantity_delta": "1",
                        "reason": "Legacy adj 12",
                    },
                    f"admin_correction:{u1.id.hex[:12]}:{{key}}",
                    inact,
                ),
                (
                    "stock_adjustment",
                    "adjustments",
                    "loss_write_off",
                    Decimal(2),
                    Decimal(1),
                    {
                        "movement_type": "loss_write_off",
                        "quantity_delta": "-1",
                        "reason": "Legacy loss full",
                    },
                    f"loss_write_off:{u1.id.hex}:{{key}}",
                    res,
                ),
                (
                    "physical_count",
                    "physical-counts",
                    "admin_correction",
                    Decimal(1),
                    Decimal(2),
                    {"counted_quantity": "8", "expected_revision": "10", "reason": "Legacy pc 12"},
                    f"admin_correction:physical_count:{u1.id.hex[:12]}:{{key}}",
                    res,
                ),
                (
                    "physical_count",
                    "physical-counts",
                    "admin_correction",
                    Decimal(1),
                    Decimal(2),
                    {"counted_quantity": "8", "expected_revision": "10", "reason": "Legacy pc full"},
                    f"admin_correction:physical_count:{u1.id.hex}:{{key}}",
                    inact,
                ),
            )
            for lidx, (op, route, mv_type, oh_b, oh_a, req_body, fmt, tgt) in enumerate(leg_specs):
                lk = f"leg-{rtype[:1]}-{lidx}-{suffix}"
                mv = InventoryMovement(
                    resource_id=tgt.id,
                    resource_type=rtype,
                    asset_id=None,
                    movement_type=mv_type,
                    quantity=Decimal(1),
                    on_hand_before=oh_b,
                    on_hand_after=oh_a,
                    reserved_before=Decimal(0),
                    reserved_after=Decimal(0),
                    allocated_before=Decimal(0),
                    allocated_after=Decimal(0),
                    unavailable_before=Decimal(0),
                    unavailable_after=Decimal(0),
                    actor_id=u1.id,
                    reason=req_body["reason"],
                    idempotency_key=fmt.format(key=lk),
                )
                db.add(mv)
                db.flush()
                legacy_cases.append(
                    {
                        "rtype": rtype,
                        "res_id": tgt.id,
                        "op": op,
                        "route": route,
                        "key": lk,
                        "body": req_body,
                    }
                )

        role_id = role.id
        read_perm_id = perm_map[PERM_INVENTORY_READ].id
        manage_perm_id = perm_map[PERM_INVENTORY_MANAGE].id
        db.commit()

    try:
        c1 = _make_client(rt_engine)
        c2 = _make_client(rt_engine)
        h1 = _login(c1, f"p483la-u1-{suffix}@example.edu", password)
        h2 = _login(c2, f"p483la-u2-{suffix}@example.edu", password)
        base = "/api/v1/inventory"

        # Deactivate both primary non-consumable resources to prove replay also precedes lifecycle state.
        for rtype in ("asset", "reusable_tool"):
            deact = c1.post(f"{base}/resources/{res_ids[rtype]}/deactivate", headers=h1)
            assert deact.status_code == 200, deact.text

        # 1. Exact replay (canonical, padded ASCII, Unicode decimal), W11 before/after, conflicts & wrong actor.
        for case in hist_cases:
            res_id = case["res_id"]
            other_id = case["other_id"]
            op = case["op"]
            route = case["route"]
            key = case["key"]
            body = case["body"]
            orig_rev = case["orig_rev"]
            expected_outcome = {
                "operation": op,
                "outcome": "committed",
                "target_type": "resource",
                "target_id": str(res_id),
                "original_status": case["status_code"],
                "original_response": case["stored_body"],
            }
            assert case["stored_body"]["replayed"] is False

            before = _full_aggregate_snapshot(pg_engine, res_id)
            out_before = c1.get(
                f"{base}/operations/{op}/outcome",
                params={"target_id": str(res_id)},
                headers={**h1, "Idempotency-Key": key},
            )
            assert out_before.status_code == 200, out_before.text
            assert out_before.headers.get("cache-control") == "no-store"
            assert out_before.json() == expected_outcome
            assert _full_aggregate_snapshot(pg_engine, res_id) == before

            for rev_repr in (str(orig_rev), f"  000{orig_rev} ", _to_arabic_indic(orig_rev)):
                replay = c1.post(
                    f"{base}/resources/{res_id}/{route}",
                    json={**body, "expected_revision": rev_repr},
                    headers={**h1, "Idempotency-Key": key},
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == {**case["stored_body"], "replayed": True}
                assert _full_aggregate_snapshot(pg_engine, res_id) == before

            out_after = c1.get(
                f"{base}/operations/{op}/outcome",
                params={"target_id": str(res_id)},
                headers={**h1, "Idempotency-Key": key},
            )
            assert out_after.status_code == 200, out_after.text
            assert out_after.headers.get("cache-control") == "no-store"
            assert out_after.json() == expected_outcome
            assert _full_aggregate_snapshot(pg_engine, res_id) == before

            # Changed canonical payload -> 409 IDEMPOTENCY_KEY_REUSED.
            changed = c1.post(
                f"{base}/resources/{res_id}/{route}",
                json={**body, "reason": "Changed reason"},
                headers={**h1, "Idempotency-Key": key},
            )
            assert changed.status_code == 409, changed.text
            assert changed.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
            assert _full_aggregate_snapshot(pg_engine, res_id) == before

            # Cross-target reuse on POST and W11 GET -> 409 IDEMPOTENCY_KEY_REUSED without leaking real target.
            cross_post = c1.post(
                f"{base}/resources/{other_id}/{route}",
                json=body,
                headers={**h1, "Idempotency-Key": key},
            )
            assert cross_post.status_code == 409, cross_post.text
            assert cross_post.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
            assert str(res_id) not in cross_post.text
            cross_get = c1.get(
                f"{base}/operations/{op}/outcome",
                params={"target_id": str(other_id)},
                headers={**h1, "Idempotency-Key": key},
            )
            assert cross_get.status_code == 409, cross_get.text
            assert cross_get.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
            assert str(res_id) not in cross_get.text
            assert _full_aggregate_snapshot(pg_engine, res_id) == before

            # Wrong actor cannot recover actor1's committed result via W11 or POST replay.
            wrong_get = c2.get(
                f"{base}/operations/{op}/outcome",
                params={"target_id": str(res_id)},
                headers={**h2, "Idempotency-Key": key},
            )
            assert wrong_get.status_code == 200, wrong_get.text
            assert wrong_get.json() == {
                "operation": op,
                "outcome": "unknown",
                "target_type": None,
                "target_id": None,
                "original_status": None,
                "original_response": None,
            }
            wrong_post = c2.post(
                f"{base}/resources/{res_id}/{route}",
                json={**body, "expected_revision": "10"},
                headers={**h2, "Idempotency-Key": key},
            )
            if op == "stock_receipt":
                assert wrong_post.status_code == 409, wrong_post.text
                assert wrong_post.json()["code"] == "INACTIVE_RESOURCE"
            else:
                assert wrong_post.status_code == 422, wrong_post.text
                assert wrong_post.json()["code"] == "VALIDATION_ERROR"
            assert _full_aggregate_snapshot(pg_engine, res_id) == before

        # 2. Separate revocation of inventory.manage and inventory.read blocks replay and W11.
        sample = hist_cases[0]
        before_perm = _full_aggregate_snapshot(pg_engine, sample["res_id"])
        for revoke_id, restore_id in (
            (manage_perm_id, None),
            (read_perm_id, manage_perm_id),
        ):
            with Session(pg_engine) as db:
                if restore_id is not None:
                    db.add(RolePermission(role_id=role_id, permission_id=restore_id))
                db.execute(
                    delete(RolePermission).where(
                        RolePermission.role_id == role_id,
                        RolePermission.permission_id == revoke_id,
                    )
                )
                db.commit()
            d_post = c1.post(
                f"{base}/resources/{sample['res_id']}/{sample['route']}",
                json=sample["body"],
                headers={**h1, "Idempotency-Key": sample["key"]},
            )
            assert d_post.status_code == 403, d_post.text
            assert d_post.json()["code"] == "PERMISSION_DENIED"
            d_get = c1.get(
                f"{base}/operations/{sample['op']}/outcome",
                params={"target_id": str(sample["res_id"])},
                headers={**h1, "Idempotency-Key": sample["key"]},
            )
            assert d_get.status_code == 403, d_get.text
            assert d_get.json()["code"] == "PERMISSION_DENIED"
            assert _full_aggregate_snapshot(pg_engine, sample["res_id"]) == before_perm

        # Restore permissions and verify recovery succeeds again.
        with Session(pg_engine) as db:
            db.add(RolePermission(role_id=role_id, permission_id=read_perm_id))
            db.commit()
        ok_post = c1.post(
            f"{base}/resources/{sample['res_id']}/{sample['route']}",
            json=sample["body"],
            headers={**h1, "Idempotency-Key": sample["key"]},
        )
        assert ok_post.status_code == 200, ok_post.text
        assert ok_post.json() == {**sample["stored_body"], "replayed": True}
        ok_get = c1.get(
            f"{base}/operations/{sample['op']}/outcome",
            params={"target_id": str(sample["res_id"])},
            headers={**h1, "Idempotency-Key": sample["key"]},
        )
        assert ok_get.status_code == 200, ok_get.text
        assert ok_get.json()["outcome"] == "committed"
        assert _full_aggregate_snapshot(pg_engine, sample["res_id"]) == before_perm

        # 3. Legacy ledger-only evidence triggers 409 / legacy_reconciliation_required before guard.
        for case in legacy_cases:
            before_leg = _full_aggregate_snapshot(pg_engine, case["res_id"])
            leg_post = c1.post(
                f"{base}/resources/{case['res_id']}/{case['route']}",
                json=case["body"],
                headers={**h1, "Idempotency-Key": case["key"]},
            )
            assert leg_post.status_code == 409, f"{case['rtype']}/{case['op']}/{case['key']}: {leg_post.text}"
            assert leg_post.json()["code"] == "LEGACY_RECONCILIATION_REQUIRED"
            leg_get = c1.get(
                f"{base}/operations/{case['op']}/outcome",
                params={"target_id": str(case["res_id"])},
                headers={**h1, "Idempotency-Key": case["key"]},
            )
            assert leg_get.status_code == 200, leg_get.text
            assert leg_get.headers.get("cache-control") == "no-store"
            assert leg_get.json() == {
                "operation": case["op"],
                "outcome": "legacy_reconciliation_required",
                "target_type": None,
                "target_id": None,
                "original_status": None,
                "original_response": None,
            }
            assert _full_aggregate_snapshot(pg_engine, case["res_id"]) == before_leg
    finally:
        with Session(pg_engine) as cl:
            cl.execute(delete(IdempotencyRecord))
            cl.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            cl.execute(delete(InventoryMovement))
            cl.execute(delete(ResourceAsset))
            cl.execute(delete(Resource))
            cl.execute(delete(Category))
            cl.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            cl.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            cl.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            if created_perm_ids:
                cl.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            cl.execute(delete(Role).where(Role.id.in_(role_ids)))
            cl.execute(delete(User).where(User.id.in_(user_ids)))
            cl.commit()


@pytest.fixture
def n1a_inventory(pg_engine, rt_engine):
    """Own only this test's rows, with a separate runtime-backed client per login."""
    suffix = make_unique_suffix()
    password = uuid.uuid4().hex + "!Aa9"
    with Session(pg_engine) as db:
        role = Role(name=f"n1a-{suffix}")
        category = Category(name=f"N1A {suffix}", slug=f"n1a-{suffix}")
        users = [
            User(
                full_name=f"N1A {label}",
                email=f"n1a-{label}-{suffix}@example.edu",
                password_hash=hash_password(password),
                is_active=True,
            )
            for label in ("primary", "other")
        ]
        db.add_all([role, category, *users])
        db.flush()
        role_id, category_id = role.id, category.id
        user_ids = [user.id for user in users]
        emails = [user.email for user in users]
        created_perms = []
        for code in (PERM_INVENTORY_READ, PERM_INVENTORY_MANAGE):
            perm = db.scalar(select(Permission).where(Permission.code == code))
            if perm is None:
                perm = Permission(code=code)
                db.add(perm)
                db.flush()
                created_perms.append(perm.id)
            db.add(RolePermission(role_id=role_id, permission_id=perm.id))
        db.add_all([UserRole(user_id=user_id, role_id=role_id) for user_id in user_ids])
        db.commit()

    def resource(qty="0", kind="consumable"):
        with Session(pg_engine) as db:
            row = Resource(
                category_id=category_id,
                sku=f"N1A-{uuid.uuid4().hex}",
                name="N1A bounded inventory",
                resource_type=kind,
                usage_mode="take_away" if kind == "consumable" else "both",
                on_hand_qty=Decimal(qty),
            )
            db.add(row)
            db.flush()
            resource_id = row.id
            db.commit()
            return resource_id

    def revoke():
        with Session(pg_engine) as db:
            db.execute(delete(UserRole).where(UserRole.user_id == user_ids[0]))
            db.commit()

    try:
        with (
            _make_client(rt_engine) as first,
            _make_client(rt_engine) as second,
            _make_client(rt_engine) as other,
        ):
            auth = _login(first, emails[0], password)
            second_auth = _login(second, emails[0], password)
            other_auth = _login(other, emails[1], password)
            yield (
                resource,
                revoke,
                (first, auth),
                (second, second_auth),
                (other, other_auth),
            )
    finally:
        with Session(pg_engine) as db:
            resources = select(Resource.id).where(Resource.category_id == category_id)
            db.execute(
                delete(IdempotencyRecord).where(
                    IdempotencyRecord.actor_id.in_(user_ids)
                )
            )
            db.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
            db.execute(
                delete(InventoryMovement).where(
                    InventoryMovement.resource_id.in_(resources)
                )
            )
            db.execute(
                delete(ResourceAsset).where(ResourceAsset.resource_id.in_(resources))
            )
            db.execute(delete(Resource).where(Resource.category_id == category_id))
            db.execute(delete(Category).where(Category.id == category_id))
            db.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
            db.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            db.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
            db.execute(delete(Role).where(Role.id == role_id))
            db.execute(delete(User).where(User.id.in_(user_ids)))
            if created_perms:
                db.execute(delete(Permission).where(Permission.id.in_(created_perms)))
            db.commit()


def _n1a_outcome(client, headers, operation, target):
    return client.get(
        f"/api/v1/inventory/operations/{operation}/outcome",
        params={"target_id": str(target)},
        headers=headers,
    )


@pytest.mark.parametrize(
    "endpoint,operation,fields",
    [
        ("receipts", "stock_receipt", {"quantity": "99999999999.999"}),
        (
            "adjustments",
            "stock_adjustment",
            {"movement_type": "admin_correction", "quantity_delta": "99999999999.999"},
        ),
    ],
)
@pytest.mark.parametrize("variant", ["long", "short", "revision", "rollback"])
def test_n1a_stock_duplicate_after_resource_lock(
    pg_engine,
    n1a_inventory,
    monkeypatch,
    endpoint,
    operation,
    fields,
    variant,
):
    from test_postgres_operations_apis import _wait_for_row_lock_wait

    resource, revoke, (first, auth), (second, second_auth), _ = n1a_inventory
    target, other = resource(), resource()
    route = f"/api/v1/inventory/resources/{target}/{endpoint}"
    key = uuid.uuid4().hex
    if variant != "short":
        key = key.ljust(128, "x")
    body = {**fields, "reason": "N1A exact balance boundary"}
    if variant == "revision":
        body["expected_revision"] = "0"
    first_auth = {**auth, "Idempotency-Key": key}
    second_auth = {**second_auth, "Idempotency-Key": key}

    reached_store, second_missed, release_winner = Event(), Event(), Event()
    lookup = inventory_api.lookup_idempotency_record
    store = inventory_api.store_idempotency_record
    initial_misses = []

    def observe_lookup(session, **scope):
        hit = lookup(session, **scope)
        if hit is None and scope["idempotency_key"] == key:
            initial_misses.append(session.scalar(text("SELECT pg_backend_pid()")))
            if len(initial_misses) == 2:
                second_missed.set()
        return hit

    def pause_winner(session, **record_fields):
        record = store(session, **record_fields)
        if not reached_store.is_set():
            reached_store.set()
            assert release_winner.wait(30), (
                "test did not release the winning transaction"
            )
            if variant == "rollback":
                raise RuntimeError("N1A force winner rollback")
        return record

    before = _inventory_effects(pg_engine, target)
    with monkeypatch.context() as race:
        race.setattr(inventory_api, "lookup_idempotency_record", observe_lookup)
        race.setattr(inventory_api, "store_idempotency_record", pause_winner)
        with ThreadPoolExecutor(max_workers=2) as pool:
            leader = pool.submit(first.post, route, json=body, headers=first_auth)
            try:
                assert reached_store.wait(10)
                follower = pool.submit(
                    second.post, route, json=body, headers=second_auth
                )
                assert second_missed.wait(10)
                assert len(initial_misses) == 2
                _wait_for_row_lock_wait(pg_engine, *initial_misses, follower)
            finally:
                release_winner.set()

            if variant == "rollback":
                with pytest.raises(RuntimeError, match="N1A force winner rollback"):
                    leader.result(timeout=10)
                original = follower.result(timeout=10)
            else:
                original = leader.result(timeout=10)
                replay = follower.result(timeout=10)
                assert replay.status_code == 200, replay.text
                assert replay.json() == {**original.json(), "replayed": True}

    assert original.status_code == 201, original.text
    assert original.json()["replayed"] is False
    after = _inventory_effects(pg_engine, target)
    assert after == (
        Decimal("99999999999.999"),
        1,
        before[2] + 1,
        before[3],
        before[4] + 1,
        before[5] + 1,
    )
    with Session(pg_engine) as db:
        ledger_key = db.scalar(
            select(InventoryMovement.idempotency_key).where(
                InventoryMovement.resource_id == target
            )
        )
        assert (ledger_key is not None) == (variant == "short")
        assert (
            db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.entity_id == target)
            )
            == 1
        )
    outcome = _n1a_outcome(first, first_auth, operation, target)
    assert outcome.status_code == 200 and outcome.headers["Cache-Control"] == "no-store"
    assert outcome.json()["original_status"] == 201
    assert outcome.json()["original_response"] == original.json()

    fresh = first.post(
        route,
        json=body | {"expected_revision": "1"},
        headers={
            **auth,
            "Idempotency-Key": uuid.uuid4().hex,
        },
    )
    assert fresh.status_code == 422 and fresh.json()["code"] == "VALIDATION_ERROR"
    changed = first.post(route, json=body | {"reason": "Changed"}, headers=first_auth)
    wrong_target = first.post(
        f"/api/v1/inventory/resources/{other}/{endpoint}", json=body, headers=first_auth
    )
    for result in (changed, wrong_target):
        assert (
            result.status_code == 409
            and result.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
        )
    assert _inventory_effects(pg_engine, target) == after
    revoke()
    denied = first.post(route, json=body, headers=first_auth)
    assert denied.status_code == 403 and denied.json()["code"] == "PERMISSION_DENIED"
    assert _n1a_outcome(first, first_auth, operation, target).status_code == 403
    assert _inventory_effects(pg_engine, target) == after


@pytest.mark.parametrize("start", ["0", "1"])
@pytest.mark.parametrize(
    "first_zero,legacy_signed",
    [("0", False), ("-0.000", False), ("-0.0", True)],
)
def test_n1a_physical_count_zero_replay(
    pg_engine,
    n1a_inventory,
    start,
    first_zero,
    legacy_signed,
):
    resource, revoke, (client, auth), _, (other_actor, other_auth) = n1a_inventory
    target, other_target = resource(start), resource()
    path = f"/api/v1/inventory/resources/{target}/physical-counts"
    key = uuid.uuid4().hex
    keyed = {**auth, "Idempotency-Key": key}
    body = {
        "counted_quantity": first_zero,
        "expected_revision": "0",
        "reason": "N1A zero",
    }
    expected_status = 200 if start == "0" else 201
    before = _inventory_effects(pg_engine, target)
    response = client.post(path, json=body, headers=keyed)
    assert response.status_code == expected_status, response.text
    original = response.json()
    canonical = {
        "resource_id": str(target),
        "expected_revision": "0",
        "reason": "N1A zero",
        "counted_quantity": "0.000",
    }
    with Session(pg_engine) as db:
        record = db.scalars(
            select(IdempotencyRecord).where(IdempotencyRecord.idempotency_key == key)
        ).one()
        assert record.request_hash == compute_request_hash(canonical)
        if legacy_signed:
            # Emulate a pre-N.1A fingerprint while preserving the original response.
            record.request_hash = compute_request_hash(
                canonical | {"counted_quantity": "-0.000"}
            )
            db.commit()
    after = _inventory_effects(pg_engine, target)
    changed = int(start != "0")
    assert after == (
        Decimal(0),
        changed,
        before[2] + changed,
        before[3],
        before[4] + 1,
        before[5] + 1,
    )
    for value in ("0", "0.000", "-0", "-0.0", "-0.000"):
        replay = client.post(
            path, json=body | {"counted_quantity": value}, headers=keyed
        )
        assert replay.status_code == 200 and replay.json() == {
            **original,
            "replayed": True,
        }
    outcome = _n1a_outcome(client, keyed, "physical_count", target)
    assert outcome.status_code == 200
    assert outcome.json()["original_status"] == expected_status
    assert outcome.json()["original_response"] == original
    changed_payload = client.post(
        path, json=body | {"counted_quantity": "2"}, headers=keyed
    )
    assert changed_payload.status_code == 409
    assert changed_payload.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    wrong = client.post(
        f"/api/v1/inventory/resources/{other_target}/physical-counts",
        json=body,
        headers=keyed,
    )
    assert wrong.status_code == 409 and wrong.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    isolated = _n1a_outcome(
        other_actor, {**other_auth, "Idempotency-Key": key}, "physical_count", target
    )
    assert isolated.status_code == 200 and isolated.json()["outcome"] == "unknown"
    revoke()
    denied = client.post(path, json=body, headers=keyed)
    assert denied.status_code == 403 and denied.json()["code"] == "PERMISSION_DENIED"
    assert _n1a_outcome(client, keyed, "physical_count", target).status_code == 403
    assert _inventory_effects(pg_engine, target) == after


def test_n1a_asset_booking_duration_bounds(pg_engine, n1a_inventory):
    resource, _, (client, auth), _, _ = n1a_inventory
    target = resource(kind="asset")
    route = f"/api/v1/inventory/resources/{target}/assets"
    base = {
        "asset_tag": f"N1A-{uuid.uuid4().hex}",
        "reason": "N1A asset",
        "is_bookable": True,
    }
    maximum = 2147483647

    def register(fields, key):
        return client.post(route, json=fields, headers={**auth, "Idempotency-Key": key})

    key = uuid.uuid4().hex
    before = _inventory_effects(pg_engine, target)
    for invalid in (maximum + 1, 0, -1):
        failure = register(base | {"max_booking_duration_minutes": invalid}, key)
        assert (
            failure.status_code == 422 and failure.json()["code"] == "VALIDATION_ERROR"
        )
        assert isinstance(failure.json()["detail"], list)
    assert _inventory_effects(pg_engine, target) == before
    accepted = register(base | {"max_booking_duration_minutes": maximum}, key)
    assert accepted.status_code == 201, accepted.text
    original = accepted.json()
    assert original["asset"]["max_booking_duration_minutes"] == maximum
    asset_url = f"/api/v1/inventory/assets/{original['asset']['id']}"
    after = _inventory_effects(pg_engine, target)
    for invalid in (maximum + 1, 0, -1):
        failure = client.patch(
            asset_url, json={"max_booking_duration_minutes": invalid}, headers=auth
        )
        assert (
            failure.status_code == 422 and failure.json()["code"] == "VALIDATION_ERROR"
        )
        assert isinstance(failure.json()["detail"], list)
    assert _inventory_effects(pg_engine, target) == after
    assert client.get(asset_url).json()["max_booking_duration_minutes"] == maximum
    missing = client.patch(asset_url, json={}, headers=auth)
    assert (
        missing.status_code == 200
        and missing.json()["max_booking_duration_minutes"] == maximum
    )
    cleared = client.patch(
        asset_url,
        json={"is_bookable": False, "max_booking_duration_minutes": None},
        headers=auth,
    )
    assert (
        cleared.status_code == 200
        and cleared.json()["max_booking_duration_minutes"] is None
    )
    replay = register(base | {"max_booking_duration_minutes": maximum}, key)
    assert replay.status_code == 200 and replay.json() == {**original, "replayed": True}
    restored_limit = client.patch(
        asset_url,
        json={"is_bookable": True, "max_booking_duration_minutes": maximum},
        headers=auth,
    )
    assert restored_limit.status_code == 200
    assert restored_limit.json()["max_booking_duration_minutes"] == maximum
    for fields in (
        {"is_bookable": False},
        {"is_bookable": False, "max_booking_duration_minutes": None},
    ):
        result = register(
            base | fields | {"asset_tag": f"N1A-{uuid.uuid4().hex}"},
            uuid.uuid4().hex,
        )
        assert (
            result.status_code == 201
            and result.json()["asset"]["max_booking_duration_minutes"] is None
        )
