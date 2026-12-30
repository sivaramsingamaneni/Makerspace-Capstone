"""Guarded local integration commands. Never enter through the ordinary ASGI app."""

import argparse
import getpass
import os
import sys
import warnings
from contextlib import asynccontextmanager
from uuid import UUID

import uvicorn
from sqlalchemy import literal, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.application import create_app
from app.core.integration import (
    HOST,
    IntegrationError,
    integration_lock,
    integration_runtime_engine,
    integration_settings,
    integration_url,
    require_integration_target,
    verify_identity,
    verify_owner_revision,
)
from app.core.permissions import PERM_AUDIT_READ, PERM_INVENTORY_BROWSE, PERM_INVENTORY_READ
from app.core.security import hash_password
from app.models.identity import Permission, Role, RolePermission, User, UserRole, UserSession
from app.services.bootstrap import provision_initial_admin

ACTORS = (
    ("admin", "Integration Administrator", None),
    ("reader", "Integration Inventory Reader", PERM_INVENTORY_READ),
    ("student", "Integration Student Browser", PERM_INVENTORY_BROWSE),
    ("plain", "Integration Unprivileged Actor", None),
    ("auditor", "Integration Audit Reader", PERM_AUDIT_READ),
)


def build_server_app(settings, engine):
    """Build the integration ASGI app without importing the ordinary entrypoint."""
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def get_bound_db():
        with sessions() as session:
            yield session

    def ping_bound_db() -> None:
        try:
            with engine.connect() as connection:
                verify_identity(connection, "runtime")
        except Exception:
            raise ValueError("Integration database is unavailable.") from None

    @asynccontextmanager
    async def lifespan(_app):
        try:
            with engine.connect() as connection:
                verify_identity(connection, "runtime")
            yield
        except Exception:
            raise IntegrationError("Integration lifespan verification failed.") from None
        finally:
            engine.dispose()

    return create_app(
        settings=settings,
        session_dependency=get_bound_db,
        database_ping=ping_bound_db,
        lifespan=lifespan,
    )


def _serve(target: str, port: int) -> None:
    settings = integration_settings(target)
    runtime_url = integration_url(target, "runtime")
    verify_owner_revision(integration_url(target, "owner"))
    # Owner configuration is no longer available once the app handles requests.
    for key in list(os.environ):
        if key.upper().startswith("INTEGRATION_POSTGRES_"):
            del os.environ[key]

    engine = integration_runtime_engine(runtime_url)
    try:
        app = build_server_app(settings, engine)
        server = uvicorn.Server(
            uvicorn.Config(app, host=HOST, port=port, workers=1, lifespan="on", reload=False)
        )
        server.run()
        if not server.started:
            raise IntegrationError("Integration server did not pass startup verification.")
    finally:
        engine.dispose()


def _require_empty_auth(session: Session) -> None:
    for model in (UserRole, RolePermission, UserSession, User, Role, Permission):
        if session.scalar(select(literal(1)).select_from(model).limit(1)) is not None:
            raise IntegrationError(
                "Integration authentication tables are nonempty. One-shot seed refused."
            )


def _read_passwords() -> dict[str, str]:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        passwords = {
            key: getpass.getpass(f"Password for integration {key}: ") for key, _, _ in ACTORS
        }
    if len(set(passwords.values())) != len(ACTORS):
        raise IntegrationError("Supply distinct synthetic passwords for each actor.")
    return passwords


def _create_actor(session: Session, actor: tuple, password: str, admin_id: UUID) -> None:
    key, name, code = actor
    user = User(
        email=f"int-{key}@example.edu",
        full_name=name,
        password_hash=hash_password(password),
        is_active=True,
    )
    session.add(user)
    if code:
        permission_id = session.execute(
            select(Permission.id).where(Permission.code == code)
        ).scalar_one()
        role = Role(name=f"integration_{key}")
        session.add(role)
        session.flush()
        session.add_all(
            [
                RolePermission(role_id=role.id, permission_id=permission_id),
                UserRole(user_id=user.id, role_id=role.id, assigned_by=admin_id),
            ]
        )


def _seed_auth(target: str) -> None:
    engine = integration_runtime_engine(integration_url(target, "runtime"))
    try:
        with Session(engine) as session, session.begin():
            verify_identity(session.connection(), "runtime")
            # Serialize first-run checks even if another client bypasses the local launcher lock.
            session.execute(
                text(
                    "LOCK TABLE public.roles, public.permissions, public.role_permissions, "
                    "public.users, public.user_roles, public.user_sessions "
                    "IN SHARE ROW EXCLUSIVE MODE"
                )
            )
            _require_empty_auth(session)
            passwords = _read_passwords()
            admin = provision_initial_admin(
                session,
                email="int-admin@example.edu",
                full_name=ACTORS[0][1],
                password=passwords["admin"],
            )
            for actor in ACTORS[1:]:
                _create_actor(session, actor, passwords[actor[0]], admin.id)
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("serve", "verify-owner", "seed-auth"):
        command_parser = commands.add_parser(command, allow_abbrev=False)
        command_parser.add_argument("--target", choices=("integration",), required=True)
        if command == "serve":
            command_parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    try:
        require_integration_target(args.target)
        with integration_lock():
            if args.command == "serve":
                if not 1 <= args.port <= 65535:
                    raise IntegrationError("Integration HTTP port is out of range.")
                _serve(args.target, args.port)
            elif args.command == "verify-owner":
                verify_owner_revision(integration_url(args.target, "owner"))
                print("Integration owner identity and revision verified.")
            else:
                _seed_auth(args.target)
                print("Five synthetic integration actors created.")
        return 0
    except IntegrationError as exc:
        print(f"Integration command refused: {exc}", file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt):
        print(
            "Integration command failed. No connection or credential details displayed.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
