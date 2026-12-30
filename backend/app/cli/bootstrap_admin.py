"""Interactive CLI to provision the first Makerspace V2 administrator account.

Usage (explicit operator execution only):
    uv run --project backend python -m app.cli.bootstrap_admin \
        --email admin@example.edu --full-name "Lab Admin"

Prompts for the password interactively via ``getpass`` (never accepts passwords
via CLI flags or prints credentials).
"""

import argparse
import getpass
import sys

from app.core.config import require_ordinary_target
from app.core.database import get_session_factory
from app.services.bootstrap import provision_initial_admin
from app.services.errors import ConflictError, ValidationError


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Provision the first Makerspace V2 administrator account."
    )
    parser.add_argument("--email", required=True, help="Administrator email address.")
    parser.add_argument("--full-name", required=True, help="Administrator full name.")
    parser.add_argument(
        "--student-or-staff-id",
        default=None,
        help="Optional staff/student identifier.",
    )
    parser.add_argument("--department", default=None, help="Optional department.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        require_ordinary_target()
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if not args.email.strip() or not args.full_name.strip():
        print("Error: --email and --full-name must be non-empty.", file=sys.stderr)
        return 1

    password = getpass.getpass("Enter initial admin password (12-128 chars): ")
    confirm = getpass.getpass("Confirm initial admin password: ")
    if password != confirm:
        print("Error: passwords do not match.", file=sys.stderr)
        return 1

    session_factory = get_session_factory()
    with session_factory() as session:
        try:
            admin = provision_initial_admin(
                session,
                email=args.email,
                full_name=args.full_name,
                password=password,
                student_or_staff_id=args.student_or_staff_id,
                department=args.department,
            )
            session.commit()
        except (ConflictError, ValidationError) as exc:
            session.rollback()
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    print(f"Initial administrator provisioned successfully (id={admin.id}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
