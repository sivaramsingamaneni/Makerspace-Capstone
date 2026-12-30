"""Offline safety, target-guard, journal, and recovery tests for the portable fixture runner.

Uses httpx.MockTransport and tmp_path exclusively: zero real HTTP, zero DB,
zero .env reads, zero credentials, zero FAISS/Ollama/Neo4j imports.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.cli import inventory_fixtures as fx

MANIFEST_PATH = fx.DEFAULT_MANIFEST_PATH
DATASET_ID = fx.APPROVED_DATASET_IDENTITY
API_BASE = fx.APPROVED_API_BASE
ORIGIN = fx.APPROVED_ORIGIN
ADMIN_UUID = "00000000-0000-4000-8000-00000000a001"
SECRET_PASSWORD = "synth-test-only-pw-not-real"
SECRET_COOKIE = "opaque-session-test-val-123"
SECRET_CSRF = "csrf-test-val-456"


@pytest.fixture(autouse=True)
def _private_test_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "_private_directory", lambda: tmp_path.resolve())


def _load_real_manifest() -> tuple[dict[str, Any], str]:
    return fx.load_and_validate_manifest(MANIFEST_PATH)


def _mock_client(handler) -> httpx.Client:
    return fx._build_client(API_BASE, transport=httpx.MockTransport(handler))


def _make_fake_backend(
    manifest: dict[str, Any],
    *,
    cookie_name: str = fx.APPROVED_COOKIE_NAME,
    actor_email: str = fx.APPROVED_ADMIN_EMAIL,
    permissions: list[str] | None = None,
    preexisting_resources: int = 0,
    redirect_on: str | None = None,
    fail_post_op_seq: int | None = None,
    fail_status: int | None = None,
    w11_override: dict[str, Any] | None = None,
    non_w10_lookup_override: dict[str, list[dict[str, Any]]] | None = None,
    student_mode: bool = False,
) -> tuple[Any, dict[str, Any]]:
    perms = (
        permissions
        if permissions is not None
        else ["inventory.read", "inventory.manage", "reports.read", "audit.read"]
    )
    state: dict[str, Any] = {
        "categories": [],
        "resources": [],
        "assets": [],
        "movements": [],
        "durable": {},
        "audit_counts": {
            k: 0
            for k in manifest["expected_final_state"]["totals"]["audit_logs_by_action"]
        },
        "mutation_calls": [],
        "audit_rows": [],
        "w11_calls": [],
        "seq": 0,
        "res_by_id": {},
        "cat_by_id": {},
        "ast_by_id": {},
    }
    if preexisting_resources:
        for i in range(preexisting_resources):
            state["resources"].append(
                {
                    "id": str(uuid.uuid4()),
                    "sku": f"PRE-{i:03d}",
                    "name": f"Existing {i}",
                }
            )

    def _resp(
        status: int, body: Any, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        return httpx.Response(status, json=body, headers=headers)

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if redirect_on and path.endswith(redirect_on):
            return httpx.Response(
                302, headers={"Location": "http://evil.example/steal"}
            )

        if path == "/api/v1/auth/login" and request.method == "POST":
            hdrs = {"Set-Cookie": f"{cookie_name}={SECRET_COOKIE}; HttpOnly; Path=/"}
            return _resp(
                200,
                {
                    "user": {"id": ADMIN_UUID, "email": actor_email, "is_active": True},
                    "csrf_token": SECRET_CSRF,
                },
                headers=hdrs,
            )
        if path == "/api/v1/auth/me":
            if student_mode:
                return _resp(
                    200,
                    {
                        "user": {
                            "id": "00000000-0000-4000-8000-00000000b001",
                            "email": fx.APPROVED_STUDENT_EMAIL,
                            "is_active": True,
                        },
                        "permissions": ["inventory.browse"],
                    },
                )
            return _resp(
                200,
                {
                    "user": {"id": ADMIN_UUID, "email": actor_email, "is_active": True},
                    "permissions": perms,
                },
            )
        if path == "/api/v1/auth/csrf":
            return _resp(200, {"csrf_token": SECRET_CSRF})
        if path == "/api/v1/auth/logout":
            return _resp(200, {"detail": "Logged out."})

        if path == "/api/v1/inventory/catalog/resources":
            active = [r for r in state["resources"] if r.get("is_active", True)]
            return _resp(
                200, {"items": active, "total": len(active), "limit": 100, "offset": 0}
            )
        if path == "/api/v1/inventory/catalog/categories":
            active = [c for c in state["categories"] if c.get("is_active", True)]
            return _resp(
                200, {"items": active, "total": len(active), "limit": 100, "offset": 0}
            )

        if path == "/api/v1/reports/dashboard":
            active = [r for r in state["resources"] if r["is_active"]]
            total_oh = sum(Decimal(r["on_hand_qty"]) for r in active)
            low_c = sum(
                1
                for r in active
                if Decimal(0)
                < Decimal(r["on_hand_qty"])
                <= Decimal(r["low_stock_threshold"])
            )
            oos_c = sum(1 for r in active if Decimal(r["on_hand_qty"]) == Decimal(0))
            return _resp(
                200,
                {
                    "inventory": {
                        "active_resource_count": len(active),
                        "low_stock_count": low_c,
                        "out_of_stock_count": oos_c,
                        "total_on_hand_qty": f"{total_oh:.3f}",
                        "total_available_qty": f"{total_oh:.3f}",
                    }
                },
            )
        if path == "/api/v1/reports/low-stock":
            active = [
                r
                for r in state["resources"]
                if r["is_active"]
                and Decimal(r["on_hand_qty"]) <= Decimal(r["low_stock_threshold"])
            ]
            return _resp(
                200, {"items": active, "total": len(active), "limit": 100, "offset": 0}
            )

        if path == "/api/v1/audit-logs":
            rows = state["audit_rows"]
            offset = int(request.url.params.get("offset", "0"))
            limit = int(request.url.params.get("limit", "100"))
            return _resp(
                200,
                {
                    "items": rows[offset : offset + limit],
                    "total": len(rows),
                    "limit": limit,
                    "offset": offset,
                },
            )

        if path.startswith("/api/v1/inventory/operations/") and path.endswith(
            "/outcome"
        ):
            op_name = path.split("/")[-2]
            key = request.headers.get("Idempotency-Key")
            tid = request.url.params.get("target_id")
            state["w11_calls"].append((op_name, tid, key))
            if w11_override is not None:
                if "raw_status" in w11_override:
                    return _resp(
                        w11_override["raw_status"],
                        w11_override["body"],
                        headers={"Cache-Control": "no-store"},
                    )
                return _resp(200, w11_override, headers={"Cache-Control": "no-store"})
            rec = state["durable"].get((op_name, key))
            if rec is None:
                return _resp(
                    200,
                    {
                        "operation": op_name,
                        "outcome": "unknown",
                        "target_type": None,
                        "target_id": None,
                        "original_status": None,
                        "original_response": None,
                    },
                    headers={"Cache-Control": "no-store"},
                )
            if rec["target_id"] != tid:
                return _resp(
                    409,
                    {"detail": "target mismatch", "code": "IDEMPOTENCY_KEY_REUSED"},
                    headers={"Cache-Control": "no-store"},
                )
            return _resp(
                200,
                {
                    "operation": op_name,
                    "outcome": "committed",
                    "target_type": rec["target_type"],
                    "target_id": rec["target_id"],
                    "original_status": rec["status"],
                    "original_response": rec["body"],
                },
                headers={"Cache-Control": "no-store"},
            )

        if request.method == "GET":
            offset = int(request.url.params.get("offset", "0"))
            limit = int(request.url.params.get("limit", "100"))
            if path == "/api/v1/inventory/categories":
                if non_w10_lookup_override and "categories" in non_w10_lookup_override:
                    items = non_w10_lookup_override["categories"]
                else:
                    q = request.url.params.get("q")
                    items = [
                        c
                        for c in state["categories"]
                        if not q
                        or q.lower() in c["slug"].lower()
                        or q.lower() in c["name"].lower()
                    ]
                return _resp(
                    200,
                    {
                        "items": items[offset : offset + limit],
                        "total": len(items),
                        "limit": limit,
                        "offset": offset,
                    },
                )
            if path.startswith("/api/v1/inventory/categories/"):
                cid = path.rsplit("/", 1)[-1]
                cat = state["cat_by_id"].get(cid)
                return _resp(200, cat) if cat else _resp(404, {"detail": "not found"})
            if path == "/api/v1/inventory/resources":
                q = request.url.params.get("q")
                items = [
                    r
                    for r in state["resources"]
                    if not q or q.lower() in r["sku"].lower()
                ]
                if request.url.params.get("is_active") == "true":
                    items = [r for r in items if r["is_active"]]
                wanted = request.url.params.get("stock_status")
                if wanted:

                    def classify(row):
                        qty = Decimal(row["available_qty"])
                        if qty == 0:
                            return "out_of_stock"
                        return (
                            "low_stock"
                            if qty <= Decimal(row["low_stock_threshold"])
                            else "in_stock"
                        )

                    items = [r for r in items if classify(r) == wanted]
                return _resp(
                    200,
                    {
                        "items": items[offset : offset + limit],
                        "total": len(items),
                        "limit": limit,
                        "offset": offset,
                    },
                )
            if path.startswith("/api/v1/inventory/resources/"):
                rid = path.rsplit("/", 1)[-1]
                res = state["res_by_id"].get(rid)
                return _resp(200, res) if res else _resp(404, {"detail": "not found"})
            if path == "/api/v1/inventory/assets":
                items = state["assets"]
                return _resp(
                    200,
                    {
                        "items": items[offset : offset + limit],
                        "total": len(items),
                        "limit": limit,
                        "offset": offset,
                    },
                )
            if path.startswith("/api/v1/inventory/assets/") and path.endswith("/admin"):
                aid = path.split("/")[-2]
                asset = state["ast_by_id"][aid]
                meta = next(
                    a
                    for a in manifest["assets"]
                    if a["asset_tag"] == asset["asset_tag"]
                )
                return _resp(200, {**asset, "notes": meta["notes"]})
            if path == "/api/v1/inventory/movements":
                items = state["movements"]
                return _resp(
                    200,
                    {
                        "items": items[offset : offset + limit],
                        "total": len(items),
                        "limit": limit,
                        "offset": offset,
                    },
                )

        # Mutating endpoints
        state["seq"] += 1
        state["mutation_calls"].append(
            (request.method, path, request.headers.get("Idempotency-Key"))
        )
        if fail_post_op_seq is not None and state["seq"] == fail_post_op_seq:
            if fail_status is not None:
                return _resp(fail_status, {"detail": "injected failure"})
            raise httpx.ReadTimeout("simulated timeout")

        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        if path == "/api/v1/inventory/categories" and request.method == "POST":
            cid = str(uuid.uuid4())
            obj = {
                "id": cid,
                "description": payload.get("description"),
                "parent_id": payload.get("parent_id"),
                "slug": payload["slug"],
                "name": payload["name"],
                "is_active": True,
            }
            state["categories"].append(obj)
            state["cat_by_id"][cid] = obj
            state["audit_counts"]["category.created"] += 1
            return _resp(201, obj)
        if path.endswith("/deactivate") and "/categories/" in path:
            cid = path.split("/")[-2]
            state["cat_by_id"][cid]["is_active"] = False
            state["audit_counts"]["category.deactivated"] += 1
            return _resp(200, state["cat_by_id"][cid])
        if path == "/api/v1/inventory/resources" and request.method == "POST":
            rid = str(uuid.uuid4())
            obj = {
                "id": rid,
                "category_id": payload["category_id"],
                "unit_of_measure": payload["unit_of_measure"],
                "description": payload.get("description"),
                "location": payload.get("location"),
                "requires_approval": payload["requires_approval"],
                "sku": payload["sku"],
                "name": payload["name"],
                "resource_type": payload["resource_type"],
                "usage_mode": payload["usage_mode"],
                "low_stock_threshold": f"{Decimal(str(payload['low_stock_threshold'])):.3f}",
                "on_hand_qty": "0.000",
                "reserved_qty": "0.000",
                "allocated_qty": "0.000",
                "unavailable_qty": "0.000",
                "available_qty": "0.000",
                "inventory_revision": "0",
                "is_active": True,
            }
            state["resources"].append(obj)
            state["res_by_id"][rid] = obj
            state["audit_counts"]["resource.created"] += 1
            return _resp(201, obj)
        if path.endswith("/deactivate") and "/resources/" in path:
            rid = path.split("/")[-2]
            state["res_by_id"][rid]["is_active"] = False
            state["audit_counts"]["resource.deactivated"] += 1
            return _resp(200, state["res_by_id"][rid])
        if path.endswith("/receipts"):
            rid = path.split("/")[-2]
            res = state["res_by_id"][rid]
            qty = Decimal(str(payload["quantity"]))
            res["on_hand_qty"] = f"{Decimal(res['on_hand_qty']) + qty:.3f}"
            res["available_qty"] = res["on_hand_qty"]
            res["inventory_revision"] = str(int(res["inventory_revision"]) + 1)
            mv = {"id": str(uuid.uuid4()), "movement_type": "stock_receipt"}
            state["movements"].append(mv)
            state["audit_counts"]["inventory.stock_receipt_recorded"] += 1
            body = {"resource": copy.deepcopy(res), "movement": mv, "replayed": False}
            state["durable"][("stock_receipt", request.headers["Idempotency-Key"])] = {
                "target_type": "resource",
                "target_id": rid,
                "status": 201,
                "body": body,
            }
            return _resp(201, body)
        if path.endswith("/adjustments"):
            rid = path.split("/")[-2]
            res = state["res_by_id"][rid]
            delta = Decimal(str(payload["quantity_delta"]))
            res["on_hand_qty"] = f"{Decimal(res['on_hand_qty']) + delta:.3f}"
            res["available_qty"] = res["on_hand_qty"]
            res["inventory_revision"] = str(int(res["inventory_revision"]) + 1)
            mv = {"id": str(uuid.uuid4()), "movement_type": payload["movement_type"]}
            state["movements"].append(mv)
            state["audit_counts"]["inventory.stock_adjusted"] += 1
            body = {"resource": copy.deepcopy(res), "movement": mv, "replayed": False}
            state["durable"][
                ("stock_adjustment", request.headers["Idempotency-Key"])
            ] = {
                "target_type": "resource",
                "target_id": rid,
                "status": 201,
                "body": body,
            }
            return _resp(201, body)
        if path.endswith("/physical-counts"):
            rid = path.split("/")[-2]
            res = state["res_by_id"][rid]
            counted = Decimal(str(payload["counted_quantity"]))
            cur = Decimal(res["on_hand_qty"])
            if counted == cur:
                state["audit_counts"]["inventory.physical_count_verified"] += 1
                body = {
                    "resource": copy.deepcopy(res),
                    "movement": None,
                    "no_change": True,
                    "replayed": False,
                }
                st = 200
            else:
                res["on_hand_qty"] = f"{counted:.3f}"
                res["available_qty"] = res["on_hand_qty"]
                res["inventory_revision"] = str(int(res["inventory_revision"]) + 1)
                mv = {"id": str(uuid.uuid4()), "movement_type": "consumable_adjustment"}
                state["movements"].append(mv)
                state["audit_counts"]["inventory.physical_count_adjusted"] += 1
                body = {
                    "resource": copy.deepcopy(res),
                    "movement": mv,
                    "no_change": False,
                    "replayed": False,
                }
                st = 201
            state["durable"][("physical_count", request.headers["Idempotency-Key"])] = {
                "target_type": "resource",
                "target_id": rid,
                "status": st,
                "body": body,
            }
            return _resp(st, body)
        if path.endswith("/assets"):
            rid = path.split("/")[-2]
            res = state["res_by_id"][rid]
            aid = str(uuid.uuid4())
            ast = {
                "id": aid,
                "resource_id": rid,
                "asset_tag": payload["asset_tag"],
                "resource_type": res["resource_type"],
                "usage_mode": res["usage_mode"],
                "serial_number": payload.get("serial_number"),
                "condition": payload["condition"],
                "location": payload.get("location"),
                "purchased_at": payload.get("purchased_at"),
                "status": "available",
                "is_bookable": payload["is_bookable"],
                "max_booking_duration_minutes": payload["max_booking_duration_minutes"],
            }
            state["assets"].append(ast)
            state["ast_by_id"][aid] = ast
            res["on_hand_qty"] = f"{Decimal(res['on_hand_qty']) + Decimal(1):.3f}"
            res["available_qty"] = res["on_hand_qty"]
            res["inventory_revision"] = str(int(res["inventory_revision"]) + 1)
            mv = {"id": str(uuid.uuid4()), "movement_type": "stock_receipt"}
            state["movements"].append(mv)
            state["audit_counts"]["asset.registered"] += 1
            body = {
                "asset": copy.deepcopy(ast),
                "resource": copy.deepcopy(res),
                "movement": mv,
                "replayed": False,
            }
            state["durable"][("asset_register", request.headers["Idempotency-Key"])] = {
                "target_type": "resource",
                "target_id": rid,
                "status": 201,
                "body": body,
            }
            return _resp(201, body)
        if path.endswith("/retire"):
            aid = path.split("/")[-2]
            ast = state["ast_by_id"][aid]
            res = state["res_by_id"][ast["resource_id"]]
            ast["status"] = "retired"
            ast["is_bookable"] = False
            ast["max_booking_duration_minutes"] = None
            res["on_hand_qty"] = f"{Decimal(res['on_hand_qty']) - Decimal(1):.3f}"
            res["available_qty"] = res["on_hand_qty"]
            res["inventory_revision"] = str(int(res["inventory_revision"]) + 1)
            mv = {"id": str(uuid.uuid4()), "movement_type": "retirement_disposal"}
            state["movements"].append(mv)
            state["audit_counts"]["asset.retired"] += 1
            body = {
                "asset": copy.deepcopy(ast),
                "resource": copy.deepcopy(res),
                "movement": mv,
                "replayed": False,
            }
            state["durable"][("asset_retire", request.headers["Idempotency-Key"])] = {
                "target_type": "resource_asset",
                "target_id": aid,
                "status": 200,
                "body": body,
            }
            return _resp(200, body)
        raise AssertionError(f"Unhandled request: {request.method} {path}")

    def audited_handler(request):
        before_seq = state["seq"]
        response = _handler(request)
        if state["seq"] == before_seq or response.status_code >= 300:
            return response
        op = manifest["ordered_mutations"][before_seq]
        phase = op["phase"]
        payload = json.loads(request.content) if request.content else {}
        data = response.json()
        action = op["audit_action"]
        if phase.startswith("categories_"):
            entity, kind = data, "category"
            after = {k: data[k] for k in ("slug", "name", "parent_id", "is_active")}
        elif phase.startswith("asset_"):
            entity, kind = data["asset"], "resource_asset"
            after = {
                k: entity[k]
                for k in (
                    "resource_id",
                    "asset_tag",
                    "serial_number",
                    "status",
                    "condition",
                    "is_bookable",
                    "max_booking_duration_minutes",
                )
            }
            after.update(
                movement_id=data["movement"]["id"],
                on_hand_qty=data["resource"]["on_hand_qty"],
            )
            if phase == "asset_retirements":
                after["reason"] = payload["reason"]
        else:
            entity, kind = data.get("resource", data), "resource"
            after = copy.deepcopy(entity)
            if data.get("movement"):
                after.update(
                    movement_id=data["movement"]["id"],
                    movement_type=data["movement"]["movement_type"],
                )
            if phase == "physical_counts":
                after["counted_quantity"] = payload["counted_quantity"]
        movement = data.get("movement")
        if movement:
            resource = data["resource"]
            delta = Decimal(op["expected_on_hand_delta"])
            movement.update(
                {
                    "resource_id": resource["id"],
                    "resource_type": resource["resource_type"],
                    "asset_id": data.get("asset", {}).get("id"),
                    "actor_id": ADMIN_UUID,
                    "reason": payload["reason"],
                    "reference_type": payload.get("reference_type"),
                    "reference_id": payload.get("reference_id"),
                    "quantity": str(abs(delta)),
                    "on_hand_after": resource["on_hand_qty"],
                    "on_hand_before": str(Decimal(resource["on_hand_qty"]) - delta),
                    **{
                        f"{k}_{side}": "0.000"
                        for k in ("reserved", "allocated", "unavailable")
                        for side in ("before", "after")
                    },
                }
            )
            state["movements"][-1].update(movement)
        if op["w10_operation"]:
            state["durable"][(op["w10_operation"], request.headers["Idempotency-Key"])][
                "body"
            ] = data
        state["audit_rows"].append(
            {
                "id": str(uuid.uuid4()),
                "actor_id": ADMIN_UUID,
                "entity_id": entity["id"],
                "action": action,
                "entity_type": kind,
                "after_data": after,
                "reason": payload.get("reason")
                if op["w10_operation"] and kind != "resource_asset"
                else None,
            }
        )
        return _resp(response.status_code, data)

    return audited_handler, state


def test_valid_manifest_and_exact_decimal_preservation():
    manifest, sha = _load_real_manifest()
    assert manifest["manifest_version"] == "inventory-fixtures-v1"
    assert len(sha) == 64
    assert len(manifest["ordered_mutations"]) == 34
    pla_rcp = next(
        o for o in manifest["ordered_mutations"] if o["op_id"] == "op_rcp_pla_01"
    )
    assert pla_rcp["body"]["quantity"] == "12.500"
    assert isinstance(pla_rcp["body"]["quantity"], str)


def test_manifest_hash_mismatch_and_invalid_structures(tmp_path: Path):
    manifest, _ = _load_real_manifest()
    with pytest.raises(fx.FixtureRunnerError, match="SHA-256 mismatch"):
        fx.load_and_validate_manifest(MANIFEST_PATH, expected_sha256="0" * 64)

    bad_struct = tmp_path / "bad_struct.json"
    bad_struct.write_text(
        json.dumps({"manifest_version": "inventory-fixtures-v1"}), encoding="utf-8"
    )
    with pytest.raises(fx.FixtureRunnerError, match="SHA-256 mismatch"):
        fx.load_and_validate_manifest(bad_struct)

    dup_alias = copy.deepcopy(manifest)
    dup_alias["resources"][0]["alias"] = dup_alias["categories"][0]["alias"]
    dup_p = tmp_path / "dup.json"
    dup_p.write_text(json.dumps(dup_alias), encoding="utf-8")
    with pytest.raises(fx.FixtureRunnerError, match="SHA-256 mismatch"):
        fx.load_and_validate_manifest(dup_p)

    bad_dep = copy.deepcopy(manifest)
    bad_dep["ordered_mutations"][0]["depends_on"] = ["op_does_not_exist"]
    dep_p = tmp_path / "dep.json"
    dep_p.write_text(json.dumps(bad_dep), encoding="utf-8")
    with pytest.raises(fx.FixtureRunnerError, match="SHA-256 mismatch"):
        fx.load_and_validate_manifest(dep_p)


@pytest.mark.parametrize(
    "bad_api",
    [
        "http://example.com:8000/api/v1",
        "http://192.168.1.10:8000/api/v1",
        "http://127.0.0.1:8001/api/v1",
        "https://127.0.0.1:8000/api/v1",
        "http://127.0.0.1:8000/api/v2",
        "http://user:pw@127.0.0.1:8000/api/v1",
        "http://127.0.0.1:8000/api/v1?x=1",
        "http://127.0.0.1:8000/api/v1#frag",
    ],
)
def test_target_url_rejections(bad_api: str):
    with pytest.raises(fx.FixtureRunnerError):
        fx.validate_target_config(
            target="integration",
            api_base=bad_api,
            origin=ORIGIN,
            dataset_id=DATASET_ID,
            manifest_dataset_id=DATASET_ID,
        )


def test_dataset_mismatch_proxy_isolation_and_redirect_refusal():
    with pytest.raises(fx.FixtureRunnerError, match="Dataset identity mismatch"):
        fx.validate_target_config(
            target="integration",
            api_base=API_BASE,
            origin=ORIGIN,
            dataset_id="wrong-dataset",
            manifest_dataset_id=DATASET_ID,
        )
    cli = fx._build_client(API_BASE)
    try:
        assert cli.trust_env is False
        assert cli.follow_redirects is False
    finally:
        cli.close()

    manifest, _ = _load_real_manifest()
    handler, _ = _make_fake_backend(manifest, redirect_on="/auth/login")
    with (
        _mock_client(handler) as mc,
        pytest.raises(fx.FixtureRunnerError, match="redirect"),
    ):
        fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )


def test_auth_cookie_actor_and_permission_guards():
    manifest, _ = _load_real_manifest()
    h_cookie, _ = _make_fake_backend(manifest, cookie_name="ms_session")
    with (
        _mock_client(h_cookie) as mc,
        pytest.raises(fx.FixtureRunnerError, match="ms_integration_session"),
    ):
        fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )
    h_actor, _ = _make_fake_backend(manifest, actor_email="other@example.edu")
    with (
        _mock_client(h_actor) as mc,
        pytest.raises(fx.FixtureRunnerError, match="actor mismatch"),
    ):
        fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )
    h_perm, _ = _make_fake_backend(manifest, permissions=["inventory.read"])
    with (
        _mock_client(h_perm) as mc,
        pytest.raises(fx.FixtureRunnerError, match="inventory.manage"),
    ):
        fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )


def test_journal_corruption_binding_repo_path_and_lock(tmp_path: Path):
    manifest, sha = _load_real_manifest()
    with pytest.raises(fx.FixtureRunnerError, match="outside the repository"):
        fx._validate_journal_path(fx.REPO_ROOT / "bad_journal.json")

    jp = tmp_path / "journal.json"
    jp.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(fx.FixtureRunnerError, match="Invalid JSON"):
        fx.load_journal(jp)

    j = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    fx.atomic_write_journal(jp, j)
    with pytest.raises(fx.FixtureRunnerError, match="manifest_sha256"):
        fx.verify_journal_binding(
            j,
            manifest_version=manifest["manifest_version"],
            manifest_sha256="f" * 64,
            api_base=API_BASE,
            dataset_id=DATASET_ID,
        )

    with (
        fx.acquire_journal_lock(jp),
        pytest.raises(fx.FixtureRunnerError, match="lock"),
        fx.acquire_journal_lock(jp),
    ):
        pass


def test_nonempty_dataset_refusal_and_pagination_preflight():
    manifest, _ = _load_real_manifest()
    handler, _ = _make_fake_backend(manifest, preexisting_resources=120)
    with _mock_client(handler) as mc:
        items, total = fx._fetch_all_pages(mc, "/inventory/resources", origin=ORIGIN)
        assert total == 120 and len(items) == 120
        with pytest.raises(fx.FixtureRunnerError, match="non-empty"):
            fx.assert_fresh_inventory_empty(mc, origin=ORIGIN)


def test_full_run_skip_completed_no_secrets_and_verify(tmp_path: Path):
    manifest, sha = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)
    jp = tmp_path / "run_journal.json"
    j = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    with _mock_client(handler) as mc:
        uid, csrf, _ = fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={
                "inventory.read",
                "inventory.manage",
                "reports.read",
                "audit.read",
            },
        )
        assert uid == ADMIN_UUID
        res = fx.run_mutations(
            client=mc,
            origin=ORIGIN,
            csrf_token=csrf,
            manifest=manifest,
            journal=j,
            journal_path=jp,
        )
        assert res == {"executed": 34, "skipped": 0, "status": "completed"}
        assert len(state["mutation_calls"]) == 34
        assert len(j["aliases"]) == 20

        # Re-run skips all 34 with zero duplicate dispatches
        res2 = fx.run_mutations(
            client=mc,
            origin=ORIGIN,
            csrf_token=csrf,
            manifest=manifest,
            journal=j,
            journal_path=jp,
        )
        assert res2 == {"executed": 0, "skipped": 34, "status": "completed"}
        assert len(state["mutation_calls"]) == 34

        # Zero credentials persisted in journal
        jraw = jp.read_text(encoding="utf-8")
        for sec in (SECRET_PASSWORD, SECRET_COOKIE, SECRET_CSRF):
            assert sec not in jraw

        # Read-only verify mode including optional student catalog
        st_handler, _ = _make_fake_backend(manifest, student_mode=True)

        # Share live state for student catalog check
        def _student_dispatch(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v1/inventory/catalog/resources":
                return httpx.Response(
                    200,
                    json={
                        "items": [r for r in state["resources"] if r["is_active"]],
                        "total": 8,
                        "limit": 100,
                        "offset": 0,
                    },
                )
            if req.url.path == "/api/v1/inventory/catalog/categories":
                return httpx.Response(
                    200,
                    json={
                        "items": [r for r in state["categories"] if r["is_active"]],
                        "total": 4,
                        "limit": 100,
                        "offset": 0,
                    },
                )
            return st_handler(req)

        with _mock_client(_student_dispatch) as sc:
            v = fx.verify_http_state(
                client=mc,
                origin=ORIGIN,
                manifest=manifest,
                journal=j,
                student_client=sc,
            )
            assert v["http_verified"] is True
            assert v["w11_committed_checked"] == 18
            assert v["inventory_business_audit_events"] == 34
            assert v["student_catalog_checked"] is True


def test_journal_write_failure_before_and_after_dispatch(tmp_path: Path, monkeypatch):
    manifest, sha = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)
    jp = tmp_path / "fail_journal.json"
    j = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    with _mock_client(handler) as mc:
        _, csrf, _ = fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )

        original_write = fx.atomic_write_journal

        # Failure BEFORE dispatch -> 0 mutations issued
        def _fail_write(_p, _d):
            raise fx.FixtureRunnerError("disk full")

        monkeypatch.setattr(fx, "atomic_write_journal", _fail_write)
        with pytest.raises(fx.FixtureRunnerError, match="disk full"):
            fx.run_mutations(
                client=mc,
                origin=ORIGIN,
                csrf_token=csrf,
                manifest=manifest,
                journal=j,
                journal_path=jp,
            )
        assert state["mutation_calls"] == []

    # Failure AFTER response -> leaves pending, halts before op 2
    monkeypatch.setattr(fx, "atomic_write_journal", original_write)
    handler2, state2 = _make_fake_backend(manifest)
    jp2 = tmp_path / "after_fail.json"
    j2 = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    real_write = fx.atomic_write_journal
    writes = {"n": 0}

    def _fail_second(p, d):
        writes["n"] += 1
        if writes["n"] == 2:
            raise fx.FixtureRunnerError("fsync failed after response")
        return real_write(p, d)

    with _mock_client(handler2) as mc2:
        _, csrf2, _ = fx.authenticate_actor(
            mc2,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )
        monkeypatch.setattr(fx, "atomic_write_journal", _fail_second)
        with pytest.raises(fx.FixtureRunnerError, match="fsync failed"):
            fx.run_mutations(
                client=mc2,
                origin=ORIGIN,
                csrf_token=csrf2,
                manifest=manifest,
                journal=j2,
                journal_path=jp2,
            )
        assert len(state2["mutation_calls"]) == 1
        persisted = fx.load_journal(jp2)
        assert (
            persisted is not None and persisted["operations"][0]["state"] == "pending"
        )


@pytest.mark.parametrize(
    "case,w11_override,expect_state",
    [
        (
            "unknown",
            {
                "operation": "stock_receipt",
                "outcome": "unknown",
                "target_type": None,
                "target_id": None,
                "original_status": None,
                "original_response": None,
            },
            "unresolved",
        ),
        (
            "legacy",
            {
                "operation": "stock_receipt",
                "outcome": "legacy_reconciliation_required",
                "target_type": None,
                "target_id": None,
                "original_status": None,
                "original_response": None,
            },
            "unresolved",
        ),
        (
            "wrong_target",
            {
                "raw_status": 409,
                "body": {"detail": "mismatch", "code": "IDEMPOTENCY_KEY_REUSED"},
            },
            "unresolved",
        ),
        ("malformed", {"unexpected": True}, "unresolved"),
    ],
)
def test_w11_recovery_halting_and_no_auto_retry(
    tmp_path: Path, case: str, w11_override: dict[str, Any], expect_state: str
):
    manifest, sha = _load_real_manifest()
    # Execute cleanly up to op 16 (first W10 receipt), then simulate timeout on op 16
    h_run, st_run = _make_fake_backend(manifest, fail_post_op_seq=16)
    jp = tmp_path / f"rec_{case}.json"
    j = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    with _mock_client(h_run) as mc:
        _, csrf, _ = fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )
        with pytest.raises(fx.FixtureRunnerError, match="unresolved"):
            fx.run_mutations(
                client=mc,
                origin=ORIGIN,
                csrf_token=csrf,
                manifest=manifest,
                journal=j,
                journal_path=jp,
            )
    assert len(st_run["mutation_calls"]) == 16
    assert j["operations"][15]["state"] == "unresolved"
    orig_key = j["operations"][15]["idempotency_key"]

    h_rec, st_rec = _make_fake_backend(manifest, w11_override=w11_override)
    with _mock_client(h_rec) as mc_rec, pytest.raises(fx.FixtureRunnerError):
        fx.recover_unresolved(
            client=mc_rec,
            origin=ORIGIN,
            manifest=manifest,
            journal=j,
            journal_path=jp,
        )
    assert j["operations"][15]["state"] == expect_state
    assert j["operations"][15]["idempotency_key"] == orig_key
    assert st_rec["mutation_calls"] == []


def test_w11_committed_recovery_and_auth_expiration(tmp_path: Path):
    manifest, sha = _load_real_manifest()
    h_exp, st_exp = _make_fake_backend(manifest, fail_post_op_seq=1, fail_status=401)
    jp_exp = tmp_path / "exp.json"
    j_exp = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    with _mock_client(h_exp) as mc:
        _, csrf, _ = fx.authenticate_actor(
            mc,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read", "inventory.manage"},
        )
        with pytest.raises(fx.AuthenticationHaltedError):
            fx.run_mutations(
                client=mc,
                origin=ORIGIN,
                csrf_token=csrf,
                manifest=manifest,
                journal=j_exp,
                journal_path=jp_exp,
            )
    assert j_exp["operations"][0]["state"] == "unresolved"
    assert len(st_exp["mutation_calls"]) == 1

    # A matching category slug cannot establish that this request committed.
    slug = manifest["categories"][0]["slug"]
    h_found, st_found = _make_fake_backend(
        manifest,
        non_w10_lookup_override={
            "categories": [{"id": str(uuid.uuid4()), "slug": slug}]
        },
    )
    with (
        _mock_client(h_found) as mc,
        pytest.raises(fx.FixtureRunnerError, match="manual reconciliation"),
    ):
        fx.recover_unresolved(
            client=mc,
            origin=ORIGIN,
            manifest=manifest,
            journal=j_exp,
            journal_path=jp_exp,
        )
    assert j_exp["operations"][0]["state"] == "unresolved"
    assert j_exp["aliases"] == {} and st_found["mutation_calls"] == []

    # A coherent prefix and actual original mocked W11 result can be recovered.
    h_c, st_c = _make_fake_backend(manifest)

    def lost_response(request):
        response = h_c(request)
        if request.method == "POST" and st_c["seq"] == 16:
            raise httpx.ReadTimeout("simulated lost committed response")
        return response

    j_c = _new_journal(manifest, sha)
    with (
        _mock_client(lost_response) as mc,
        pytest.raises(fx.FixtureRunnerError, match="unresolved"),
    ):
        _run(mc, manifest, j_c, tmp_path / "wc.json")
    with _mock_client(h_c) as mc:
        res = fx.recover_unresolved(
            client=mc,
            origin=ORIGIN,
            manifest=manifest,
            journal=j_c,
            journal_path=tmp_path / "wc.json",
        )
    assert res["recovered"] == 1
    assert j_c["operations"][15]["state"] == "committed_verified"
    assert len(st_c["mutation_calls"]) == 16


def test_non_w10_absent_slug_stays_unresolved(tmp_path: Path):
    manifest, sha = _load_real_manifest()
    jp = tmp_path / "absent_non_w10.json"
    j = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    j["operations"][0].update(
        state="unresolved",
        request_payload=manifest["ordered_mutations"][0]["body"],
        recorded_at_utc=fx._now_utc(),
    )
    h_empty, st_empty = _make_fake_backend(
        manifest, non_w10_lookup_override={"categories": []}
    )
    with (
        _mock_client(h_empty) as mc,
        pytest.raises(fx.FixtureRunnerError, match="manual reconciliation"),
    ):
        fx.recover_unresolved(
            client=mc, origin=ORIGIN, manifest=manifest, journal=j, journal_path=jp
        )
    assert j["operations"][0]["state"] == "unresolved"
    assert st_empty["mutation_calls"] == []


def test_journal_op_list_mismatch_rejected():
    manifest, sha = _load_real_manifest()
    j = fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )
    with pytest.raises(fx.FixtureRunnerError, match="operation list"):
        fx.verify_journal_binding(
            j,
            manifest_version=manifest["manifest_version"],
            manifest_sha256=sha,
            api_base=API_BASE,
            dataset_id=DATASET_ID,
            expected_ops=[(1, "op_wrong")],
        )


def test_cli_plan_mode_and_no_app_imports(tmp_path: Path):
    import sys

    for forbidden in ("app.main", "app.application", "app.core.database", "faiss"):
        assert forbidden not in sys.modules
    rc = fx.main(
        [
            "plan",
            "--target",
            "integration",
            "--dataset-id",
            DATASET_ID,
            "--journal",
            str(tmp_path / "plan_journal.json"),
        ]
    )
    assert rc == 0
    _, sha = _load_real_manifest()
    assert hashlib.sha256(MANIFEST_PATH.read_bytes()).hexdigest() == sha


def _new_journal(manifest, sha):
    return fx._init_journal(
        manifest=manifest,
        manifest_sha256=sha,
        api_base=API_BASE,
        dataset_id=DATASET_ID,
        actor_email=fx.APPROVED_ADMIN_EMAIL,
        actor_uuid=ADMIN_UUID,
    )


def _run(client, manifest, journal, path):
    return fx.run_mutations(
        client=client,
        origin=ORIGIN,
        csrf_token=SECRET_CSRF,
        manifest=manifest,
        journal=journal,
        journal_path=path,
    )


@pytest.mark.parametrize("tamper", ["method", "path", "dependency", "duplicate"])
def test_unapproved_manifest_refuses_before_password_or_http(
    tmp_path, monkeypatch, tamper
):
    manifest, _ = _load_real_manifest()
    op = manifest["ordered_mutations"][0]
    if tamper == "method":
        op["method"] = "PATCH"
    elif tamper == "path":
        op["path"] += "/invalid"
    elif tamper == "dependency":
        op["depends_on"] = [manifest["ordered_mutations"][1]["op_id"]]
    raw = json.dumps(manifest)
    if tamper == "duplicate":
        raw = '{"manifest_version":"duplicate",' + raw[1:]
        with pytest.raises(fx.FixtureRunnerError, match="Duplicate JSON"):
            fx._load_json_exact(raw.encode(), "synthetic manifest")
    file = tmp_path / "changed.json"
    file.write_text(raw, encoding="utf-8")
    no_call = lambda *a, **k: pytest.fail(
        "Manifest must be refused before any auth or HTTP"
    )
    monkeypatch.setattr(fx, "_read_password_interactive", no_call)
    monkeypatch.setattr(fx, "_build_client", no_call)
    assert (
        fx.main(
            [
                "run",
                "--target",
                "integration",
                "--dataset-id",
                DATASET_ID,
                "--journal",
                str(tmp_path / "unused.json"),
                "--manifest",
                str(file),
                "--expected-manifest-sha256",
                hashlib.sha256(file.read_bytes()).hexdigest(),
            ]
        )
        == 1
    )


@pytest.mark.parametrize(
    "method,path",
    [
        ("POST", "/inventory/not-an-operation"),
        ("PATCH", "/inventory/categories"),
        ("GET", "//127.0.0.1:8000/api/v1/auth/me"),
        ("GET", "http://127.0.0.1:8000/api/v1/auth/me"),
        ("GET", "/inventory/../auth/me"),
        ("GET", "/inventory/%2e%2e/auth/me"),
        ("GET", "/auth/me?extra=1"),
        ("GET", "/auth/me#extra"),
    ],
)
def test_final_request_boundary_refuses_without_sending(method, path):
    with (
        _mock_client(lambda _request: pytest.fail("No unauthorized send")) as client,
        pytest.raises(fx.FixtureRunnerError),
    ):
        client.request(method, path, headers={"Origin": ORIGIN})


def _interrupted(tmp_path, sequence):
    manifest, sha = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)
    journal = _new_journal(manifest, sha)
    path = tmp_path / "interrupted.json"

    def lost_response(request):
        result = handler(request)
        if request.method == "POST" and state["seq"] == sequence:
            raise httpx.ReadTimeout("synthetic lost response")
        return result

    with (
        _mock_client(lost_response) as client,
        pytest.raises(fx.FixtureRunnerError, match="uncertainty"),
    ):
        _run(client, manifest, journal, path)
    return manifest, journal, path, handler, state


@pytest.mark.parametrize(
    "fault",
    [
        "alias",
        "future_alias",
        "multiple_pending",
        "w10_key",
        "target",
        "status",
        "response",
    ],
)
def test_corrupt_journal_stops_before_business_reads_or_dispatch(tmp_path, fault):
    manifest, journal, path, _, _ = _interrupted(tmp_path, 16)
    if fault == "alias":
        journal["aliases"]["res_pla_healthy"] = str(uuid.uuid4())
    elif fault == "future_alias":
        journal["aliases"]["asset_cal_1"] = str(uuid.uuid4())
    elif fault == "multiple_pending":
        journal["operations"][16]["state"] = "pending"
    elif fault == "w10_key":
        journal["operations"][15]["idempotency_key"] = "substituted"
    elif fault == "target":
        journal["operations"][15]["target_uuid"] = str(uuid.uuid4())
    elif fault == "status":
        journal["operations"][0]["http_status"] = 200
    else:
        journal["operations"][0]["response"] = None
    with (
        _mock_client(
            lambda _request: pytest.fail("Corrupt journal must not be used")
        ) as client,
        pytest.raises(fx.FixtureRunnerError),
    ):
        fx.recover_unresolved(
            client=client,
            origin=ORIGIN,
            manifest=manifest,
            journal=journal,
            journal_path=path,
        )


@pytest.mark.parametrize("sequence", [16, 22, 26, 28, 34])
@pytest.mark.parametrize(
    "fault", ["wrong_nested_identity", "wrong_quantity", "missing_movement"]
)
def test_w11_rejects_wrong_nested_evidence_for_each_operation(
    tmp_path, sequence, fault
):
    manifest, journal, path, backend, state = _interrupted(tmp_path, sequence)
    before = len(state["mutation_calls"])

    def malformed(request):
        original = backend(request).json()
        snapshot = original["original_response"]
        if fault == "missing_movement":
            del snapshot["movement"]
        elif fault == "wrong_quantity":
            snapshot["movement"]["quantity"] = "123.456"
        else:
            snapshot["movement"]["resource_id"] = str(uuid.uuid4())
        return httpx.Response(200, json=original, headers={"Cache-Control": "no-store"})

    with _mock_client(malformed) as client, pytest.raises(fx.FixtureRunnerError):
        fx.recover_unresolved(
            client=client,
            origin=ORIGIN,
            manifest=manifest,
            journal=journal,
            journal_path=path,
        )
    assert journal["operations"][sequence - 1]["state"] == "unresolved"
    assert len(state["mutation_calls"]) == before
    assert len(journal["aliases"]) == sum(
        fx._creation_alias(op) is not None
        for op in manifest["ordered_mutations"][: sequence - 1]
    )


@pytest.mark.parametrize("sequence", [1, 4, 6, 7, 21])
def test_non_w10_recovery_never_adopts_current_state(tmp_path, sequence):
    manifest, journal, path, _, _ = _interrupted(tmp_path, sequence)
    # Refuse provenance regardless of whether the external object would be absent,
    # ambiguous, identical, independently created, inactive, or linked to a wrong parent.
    calls = []
    with _mock_client(
        lambda request: (
            calls.append(request) or pytest.fail("No provenance from current state")
        )
    ) as client:
        with pytest.raises(fx.FixtureRunnerError, match="manual reconciliation"):
            fx.recover_unresolved(
                client=client,
                origin=ORIGIN,
                manifest=manifest,
                journal=journal,
                journal_path=path,
            )
        with pytest.raises(fx.FixtureRunnerError, match="pending"):
            _run(client, manifest, journal, path)
    assert calls == [] and journal["operations"][sequence - 1]["state"] == "unresolved"


def test_dataset_lock_excludes_a_different_journal_and_releases_after_exception(
    tmp_path,
):
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    with (
        pytest.raises(RuntimeError, match="fixture interrupted"),
        fx.acquire_journal_lock(first),
    ):
        with (
            pytest.raises(fx.FixtureRunnerError, match="lock"),
            fx.acquire_journal_lock(second),
        ):
            pytest.fail("Second runner acquired the same dataset")
        raise RuntimeError("fixture interrupted")
    with fx.acquire_journal_lock(second):
        pass
    assert (tmp_path / fx.DATASET_LOCK_NAME).is_file()


@pytest.mark.parametrize(
    "fault", ["reset", "missing_entity", "changed_balance", "missing_w11"]
)
def test_resume_refuses_dataset_drift_with_same_actor(tmp_path, fault):
    manifest, journal, path, handler, state = _interrupted(tmp_path, 16)
    with _mock_client(handler) as client:
        assert (
            fx.recover_unresolved(
                client=client,
                origin=ORIGIN,
                manifest=manifest,
                journal=journal,
                journal_path=path,
            )["recovered"]
            == 1
        )
        if fault == "reset":
            for key in ("resources", "categories", "assets", "movements", "audit_rows"):
                state[key].clear()
            state["durable"].clear()
        elif fault == "missing_entity":
            state["categories"].pop()
        elif fault == "changed_balance":
            state["resources"][0]["on_hand_qty"] = "1.000"
        else:
            state["durable"].clear()
        with pytest.raises(fx.FixtureRunnerError):
            _run(client, manifest, journal, path)
    assert len(state["mutation_calls"]) == 16


def test_valid_partial_resume_and_completed_reset(tmp_path):
    manifest, journal, path, handler, state = _interrupted(tmp_path, 16)
    with _mock_client(handler) as client:
        assert (
            fx.recover_unresolved(
                client=client,
                origin=ORIGIN,
                manifest=manifest,
                journal=journal,
                journal_path=path,
            )["recovered"]
            == 1
        )
        assert _run(client, manifest, journal, path)["executed"] == 18
        assert _run(client, manifest, journal, path)["skipped"] == 34
    empty, reset = _make_fake_backend(manifest)
    with _mock_client(empty) as client, pytest.raises(fx.FixtureRunnerError):
        _run(client, manifest, journal, path)
    assert len(state["mutation_calls"]) == 34 and reset["mutation_calls"] == []


@pytest.fixture
def completed_fixture(tmp_path):
    manifest, sha = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)
    journal = _new_journal(manifest, sha)
    with _mock_client(handler) as client:
        _run(client, manifest, journal, tmp_path / "complete.json")
    return manifest, journal, handler, state


@pytest.mark.parametrize(
    "fault",
    [
        "movement_qty",
        "movement_id",
        "asset_parent",
        "asset_condition",
        "category_parent",
        "classification",
        "wrong_audit_actor",
        "missing_event",
        "missing_handle",
        "w11_snapshot",
    ],
)
def test_full_verification_rejects_incomplete_or_unrelated_evidence(
    completed_fixture, fault
):
    manifest, journal, handler, state = completed_fixture
    if fault == "movement_qty":
        state["movements"][0]["quantity"] = "0.001"
    elif fault == "movement_id":
        state["movements"][0]["id"] = str(uuid.uuid4())
    elif fault == "asset_parent":
        state["assets"][0]["resource_id"] = str(uuid.uuid4())
    elif fault == "asset_condition":
        state["assets"][0]["condition"] = "damaged"
    elif fault == "category_parent":
        state["categories"][0]["parent_id"] = str(uuid.uuid4())
    elif fault == "wrong_audit_actor":
        state["audit_rows"][0]["actor_id"] = str(uuid.uuid4())
    elif fault == "missing_event":
        state["audit_rows"].pop()
    elif fault == "missing_handle":
        journal["operations"][15]["target_uuid"] = None
    elif fault == "w11_snapshot":
        state["durable"][next(iter(state["durable"]))]["body"]["movement"][
            "quantity"
        ] = "0.001"

    def read(request):
        if fault == "classification" and "stock_status" in request.url.params:
            return httpx.Response(
                200, json={"items": [], "total": 0, "offset": 0, "limit": 100}
            )
        return handler(request)

    with _mock_client(read) as client, pytest.raises(fx.FixtureRunnerError):
        fx.verify_http_state(
            client=client, origin=ORIGIN, manifest=manifest, journal=journal
        )
    assert len(state["mutation_calls"]) == 34


def test_partial_verification_without_journal_is_labeled(completed_fixture):
    manifest, _, handler, state = completed_fixture
    state["w11_calls"].clear()
    with _mock_client(handler) as client:
        result = fx.verify_http_state(
            client=client,
            origin=ORIGIN,
            manifest=manifest,
            actor_uuid=ADMIN_UUID,
        )
    assert result["verification_scope"] == "partial_no_journal"
    assert result["http_verified"] is False and result["w11_committed_checked"] == 0
    assert not state["w11_calls"]


def test_auth_rejects_malformed_actor_and_getpass_warning(monkeypatch):
    manifest, _ = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)

    def bad_actor(request):
        response = handler(request)
        if request.url.path.endswith("/auth/me"):
            body = response.json()
            body["user"]["id"] = "not-a-uuid"
            return httpx.Response(200, json=body)
        return response

    with (
        _mock_client(bad_actor) as client,
        pytest.raises(fx.FixtureRunnerError, match="UUID"),
    ):
        fx.authenticate_actor(
            client,
            origin=ORIGIN,
            expected_email=fx.APPROVED_ADMIN_EMAIL,
            password=SECRET_PASSWORD,
            required_permissions={"inventory.read"},
        )
    assert not state["mutation_calls"]

    def warning(_prompt):
        fx.warnings.warn("synthetic echo fallback warning", fx.getpass.GetPassWarning)
        pytest.fail("Warning did not stop fallback")

    monkeypatch.setattr(fx.getpass, "getpass", warning)
    with pytest.raises(fx.FixtureRunnerError, match="Secure interactive"):
        fx._read_password_interactive(fx.APPROVED_ADMIN_EMAIL)


@pytest.mark.parametrize(
    "fault",
    ["bool", "negative", "offset", "limit", "duplicate", "inconsistent", "empty"],
)
def test_pagination_rejects_impossible_or_duplicate_pages(fault):
    unique = [{"id": str(uuid.uuid4())} for _ in range(100)]

    def page(request):
        offset = int(request.url.params["offset"])
        result = {
            "items": unique if offset == 0 else [{"id": str(uuid.uuid4())}],
            "total": 101,
            "limit": 100,
            "offset": offset,
        }
        if fault in ("bool", "negative") and offset == 0:
            result.update(items=[], total=False if fault == "bool" else -1)
        elif fault in ("offset", "limit") and offset == 0:
            result[fault] = 200
        elif fault == "duplicate" and offset:
            result["items"] = [unique[0]]
        elif fault == "inconsistent" and offset:
            result["total"] = 102
        elif fault == "empty" and offset:
            result["items"] = []
        return httpx.Response(200, json=result)

    with _mock_client(page) as client, pytest.raises(fx.FixtureRunnerError):
        fx._fetch_all_pages(client, "/inventory/categories", origin=ORIGIN)


@pytest.mark.parametrize("point", ["mkstemp", "fsync", "replace", "directory"])
def test_real_journal_primitive_failure_before_dispatch(tmp_path, monkeypatch, point):
    manifest, sha = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)
    path = tmp_path / "primitive_failure.json"

    def fail(*_args, **_kw):
        raise OSError("synthetic write failure")

    owner, name = {
        "mkstemp": (fx.tempfile, "mkstemp"),
        "fsync": (fx.os, "fsync"),
        "replace": (fx.os, "replace"),
        "directory": (fx, "_sync_directory"),
    }[point]
    with monkeypatch.context() as patcher, _mock_client(handler) as client:
        patcher.setattr(owner, name, fail)
        with pytest.raises(fx.FixtureRunnerError, match="persist"):
            _run(client, manifest, _new_journal(manifest, sha), path)
    assert state["mutation_calls"] == []
    assert list(tmp_path.glob(".fixture-*.tmp")) == []
    if point == "directory":
        assert fx.load_journal(path)["operations"][0]["state"] == "pending"
    else:
        assert not path.exists()


def test_journal_rejects_linked_lock_and_does_not_open_predictable_temp(tmp_path):
    original = tmp_path / "ordinary.txt"
    original.write_text("preserve", encoding="utf-8")
    path = tmp_path / "journal.json"
    lock = tmp_path / fx.DATASET_LOCK_NAME
    try:
        os.link(original, lock)
    except (OSError, NotImplementedError):
        pytest.skip("Hardlinks are unavailable on this filesystem")
    with (
        pytest.raises(fx.FixtureRunnerError, match="without links"),
        fx.acquire_journal_lock(path),
    ):
        pytest.fail("Linked lock must be refused")
    lock.unlink()
    sibling = path.with_suffix(".json.tmp")
    os.link(original, sibling)
    fx.atomic_write_journal(path, {"synthetic": True})
    assert (
        original.read_text(encoding="utf-8")
        == sibling.read_text(encoding="utf-8")
        == "preserve"
    )
    path.unlink()
    path.mkdir()
    with pytest.raises(fx.FixtureRunnerError):
        fx.load_journal(path)


def test_host_and_origin_overrides_are_refused_before_transport():
    with _mock_client(lambda _request: pytest.fail("No unauthorized send")) as client:
        for headers in (
            {"Origin": ORIGIN, "Host": "unexpected.invalid"},
            {"Origin": "http://127.0.0.1:3001"},
        ):
            with pytest.raises(fx.FixtureRunnerError):
                client.get("/auth/me", headers=headers)


def test_bad_initial_w10_response_is_not_published(tmp_path):
    manifest, sha = _load_real_manifest()
    handler, state = _make_fake_backend(manifest)
    journal = _new_journal(manifest, sha)
    path = tmp_path / "bad_response.json"

    def wrong_parent(request):
        result = handler(request)
        if request.method == "POST" and state["seq"] == 28:
            data = result.json()
            data["asset"]["resource_id"] = str(uuid.uuid4())
            return httpx.Response(201, json=data)
        return result

    with (
        _mock_client(wrong_parent) as client,
        pytest.raises(fx.FixtureRunnerError, match="asset response"),
    ):
        _run(client, manifest, journal, path)
    persisted = fx.load_journal(path)
    assert persisted["operations"][27]["state"] == "unresolved"
    assert persisted["operations"][28]["state"] == "not_started"
    assert "asset_cal_1" not in persisted["aliases"]
    assert len(state["mutation_calls"]) == 28


def test_exclusive_temp_ignores_predictable_sibling(tmp_path):
    path = tmp_path / "journal.json"
    sibling = path.with_suffix(".json.tmp")
    sibling.write_text("preserve", encoding="utf-8")
    fx.atomic_write_journal(path, {"synthetic": True})
    assert sibling.read_text(encoding="utf-8") == "preserve"
    path.unlink()
    path.mkdir()
    with pytest.raises(fx.FixtureRunnerError):
        fx.load_journal(path)


def test_file_type_and_link_count_rejected_independently_of_platform():
    import stat
    from types import SimpleNamespace

    for kind, links in ((stat.S_IFREG, 2), (stat.S_IFIFO, 1)):
        with pytest.raises(fx.FixtureRunnerError, match="without links"):
            fx._check_file_info(SimpleNamespace(st_mode=kind | 0o600, st_nlink=links))
