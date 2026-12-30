"""Explicit operator CLI to synchronize canonical permissions to the existing admin role.

Usage (manual execution only — never runs automatically at app startup):
    uv run --project backend python -m app.cli.sync_permissions
    uv run --project backend python -m app.cli.sync_permissions --role-name admin
"""

import argparse
import sys

from app.core.config import require_ordinary_target
from app.core.database import get_session_factory
from app.services.bootstrap import sync_admin_permissions
from app.services.errors import NotFoundError, ValidationError


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Idempotently synchronize missing canonical permissions onto the existing admin role."
        )
    )
    parser.add_argument(
        "--role-name",
        default="admin",
        help="Existing administrator role name (default: admin).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        require_ordinary_target()
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not args.role_name.strip():
        print("Error: --role-name must be non-empty.", file=sys.stderr)
        return 1

    session_factory = get_session_factory()
    with session_factory() as session:
        try:
            result = sync_admin_permissions(session, role_name=args.role_name)
            session.commit()
        except (NotFoundError, ValidationError) as exc:
            session.rollback()
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    print(
        f"Permission synchronization complete for role '{result.role_name}': "
        f"canonical_total={result.total_canonical_permissions} "
        f"permissions_created={len(result.created_permission_codes)} "
        f"links_added={len(result.added_role_permission_codes)}"
    )
    if result.created_permission_codes:
        print(f"Created permissions: {', '.join(result.created_permission_codes)}")
    if result.added_role_permission_codes:
        print(f"Linked permissions: {', '.join(result.added_role_permission_codes)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
