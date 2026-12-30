"""Database-independent checks for category dependency lock ordering."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from app.services import categories, resources
from app.services.category_lock import (
    assert_active_category_ancestors,
    lock_category_hierarchy,
)
from app.services.errors import (
    ERR_CATEGORY_DEPENDENCY,
    ERR_LIFECYCLE_CONFLICT,
    ConflictError,
)


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_hierarchy_lock_uses_postgresql_transaction_lock(dialect):
    db = MagicMock()
    db.get_bind.return_value.dialect.name = dialect
    lock_category_hierarchy(db)
    if dialect == "postgresql":
        assert str(db.execute.call_args.args[0]) == (
            "SELECT pg_advisory_xact_lock(hashtext('makerspace_category_hierarchy'))"
        )
        db.no_autoflush.__enter__.assert_called_once()
    else:
        db.execute.assert_not_called()


@pytest.mark.parametrize("path", ["child", "resource", "move", "reactivate"])
def test_dependency_validation_follows_hierarchy_lock(path):
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"
    target, source, actor, resource_id = (uuid4() for _ in range(4))
    statements = []

    def execute(stmt):
        statements.append(stmt)
        if len(statements) == 1:
            assert "pg_advisory_xact_lock" in str(stmt)
            return MagicMock()
        result = MagicMock()
        result.one_or_none.return_value = SimpleNamespace(id=target, is_active=False)
        result.scalar_one_or_none.return_value = (
            SimpleNamespace(id=resource_id, category_id=source, is_active=False)
            if "FOR UPDATE" in str(stmt)
            else None
        )
        return result

    db.execute.side_effect = execute
    with (
        patch.object(
            categories if path == "child" else resources, "require_active_user"
        ),
        pytest.raises(ConflictError) as err,
    ):
        match path:
            case "child":
                categories.CategoryService.create_category(
                    db, actor_id=actor, name="Child", slug="child", parent_id=target
                )
            case "resource":
                resources.ResourceService.create_resource(
                    db,
                    actor_id=actor,
                    name="Item",
                    sku="item",
                    resource_type="consumable",
                    category_id=target,
                )
            case "move":
                resources.ResourceService.update_resource(
                    db, actor_id=actor, resource_id=resource_id, category_id=target
                )
            case "reactivate":
                resources.ResourceService.reactivate_resource(
                    db, actor_id=actor, resource_id=resource_id, reason="Reopen"
                )
    assert err.value.code == (
        "CATEGORY_DEPENDENCY" if path == "child" else "LIFECYCLE_CONFLICT"
    )
    assert "inactive" in str(err.value)
    assert "categories.is_active" in str(statements[-1])
    if path in {"move", "reactivate"}:
        assert "FOR UPDATE" in str(statements[1])
        assert statements[1].get_execution_options()["populate_existing"]
    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_metadata_only_resource_update_does_not_take_hierarchy_lock():
    db = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
    with patch.object(resources, "require_active_user"):
        resources.ResourceService.update_resource(
            db, actor_id=uuid4(), resource_id=uuid4()
        )
    db.get_bind.assert_not_called()
    db.execute.assert_called_once()


def _mock_chain(rows: dict):
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"

    def execute(stmt):
        text_sql = str(stmt)
        if "pg_advisory_xact_lock" in text_sql:
            return MagicMock()
        result = MagicMock()
        compiled = stmt.compile()
        cat_id = next(iter(compiled.params.values())) if compiled.params else None
        result.one_or_none.return_value = rows.get(cat_id)
        return result

    db.execute.side_effect = execute
    return db


def test_ancestor_chain_valid_grandparent_deeper_and_cycle() -> None:
    root, gp, parent = uuid4(), uuid4(), uuid4()
    valid_rows = {
        root: SimpleNamespace(id=root, parent_id=None, is_active=True),
        gp: SimpleNamespace(id=gp, parent_id=root, is_active=True),
        parent: SimpleNamespace(id=parent, parent_id=gp, is_active=True),
    }
    assert_active_category_ancestors(
        _mock_chain(valid_rows), parent, inactive_code=ERR_CATEGORY_DEPENDENCY
    )

    # Root category (start_parent_id=None) issues no queries.
    root_db = _mock_chain({})
    assert_active_category_ancestors(root_db, None, inactive_code=ERR_CATEGORY_DEPENDENCY)
    root_db.execute.assert_not_called()

    # Inactive grandparent
    gp_inactive = dict(valid_rows)
    gp_inactive[gp] = SimpleNamespace(id=gp, parent_id=root, is_active=False)
    with pytest.raises(ConflictError, match="inactive") as err_gp:
        assert_active_category_ancestors(
            _mock_chain(gp_inactive), parent, inactive_code=ERR_CATEGORY_DEPENDENCY
        )
    assert err_gp.value.code == ERR_CATEGORY_DEPENDENCY

    # Deeper inactive ancestor (great-grandparent / root)
    root_inactive = dict(valid_rows)
    root_inactive[root] = SimpleNamespace(id=root, parent_id=None, is_active=False)
    with pytest.raises(ConflictError, match="inactive") as err_deep:
        assert_active_category_ancestors(
            _mock_chain(root_inactive), parent, inactive_code=ERR_LIFECYCLE_CONFLICT
        )
    assert err_deep.value.code == ERR_LIFECYCLE_CONFLICT

    # Existing invalid cycle terminates cleanly with LIFECYCLE_CONFLICT.
    cyclic = {
        parent: SimpleNamespace(id=parent, parent_id=gp, is_active=True),
        gp: SimpleNamespace(id=gp, parent_id=parent, is_active=True),
    }
    with pytest.raises(ConflictError, match="cycle") as err_cyc:
        assert_active_category_ancestors(
            _mock_chain(cyclic), parent, inactive_code=ERR_CATEGORY_DEPENDENCY
        )
    assert err_cyc.value.code == ERR_LIFECYCLE_CONFLICT


@pytest.mark.parametrize("path", ["child", "resource", "move", "reactivate"])
def test_all_four_assignment_paths_reject_inactive_grandparent(path: str) -> None:
    gp, parent, source, actor, resource_id = (uuid4() for _ in range(5))
    chain = {
        parent: SimpleNamespace(id=parent, parent_id=gp, is_active=True),
        gp: SimpleNamespace(id=gp, parent_id=None, is_active=False),
    }
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"
    statements = []

    def execute(stmt):
        statements.append(stmt)
        sql = str(stmt)
        if "pg_advisory_xact_lock" in sql:
            return MagicMock()
        result = MagicMock()
        if "FOR UPDATE" in sql:
            result.scalar_one_or_none.return_value = SimpleNamespace(
                id=resource_id, category_id=source if path == "move" else parent, is_active=False
            )
            return result
        if "categories.parent_id" in sql:
            compiled = stmt.compile()
            cid = next(iter(compiled.params.values()))
            result.one_or_none.return_value = chain.get(cid)
            return result
        result.scalar_one_or_none.return_value = None
        return result

    db.execute.side_effect = execute
    with (
        patch.object(categories if path == "child" else resources, "require_active_user"),
        pytest.raises(ConflictError, match="Ancestor category") as err,
    ):
        match path:
            case "child":
                categories.CategoryService.create_category(
                    db, actor_id=actor, name="Child", slug="child", parent_id=parent
                )
            case "resource":
                resources.ResourceService.create_resource(
                    db,
                    actor_id=actor,
                    name="Item",
                    sku="item-sku",
                    resource_type="consumable",
                    category_id=parent,
                )
            case "move":
                resources.ResourceService.update_resource(
                    db, actor_id=actor, resource_id=resource_id, category_id=parent
                )
            case "reactivate":
                resources.ResourceService.reactivate_resource(
                    db, actor_id=actor, resource_id=resource_id, reason="Reopen"
                )
    assert err.value.code == (
        ERR_CATEGORY_DEPENDENCY if path == "child" else ERR_LIFECYCLE_CONFLICT
    )
    assert "pg_advisory_xact_lock" in str(statements[0])
    db.add.assert_not_called()
    db.flush.assert_not_called()


def test_same_category_historical_update_does_not_reject_inactive_ancestor() -> None:
    cat_id, actor, resource_id = uuid4(), uuid4(), uuid4()
    db = MagicMock()
    db.get_bind.return_value.dialect.name = "postgresql"
    db.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace(
        id=resource_id, category_id=cat_id, name="Old"
    )
    with patch.object(resources, "require_active_user"):
        res = resources.ResourceService.update_resource(
            db, actor_id=actor, resource_id=resource_id, category_id=cat_id
        )
    assert res.category_id == cat_id
    # Only lock + FOR UPDATE ran; no ancestor lookup blocked the historical same-category update.
    assert db.execute.call_count == 2
