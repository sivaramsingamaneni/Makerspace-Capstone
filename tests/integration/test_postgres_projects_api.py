"""End-to-end PostgreSQL tests for Phase 7.4.3 Projects APIs.

Authenticated strictly as ``makerspace_v2_test_runtime`` to verify least-privilege
runtime compatibility (no DELETE privilege required on projects/members/resources).
"""

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from app.core.config import Settings, get_settings
from app.core.database import get_db, validate_v2_test_database_target
from app.core.permissions import (
    PERM_PROJECTS_APPROVE,
    PERM_PROJECTS_CREATE,
    PERM_PROJECTS_MANAGE,
    PERM_PROJECTS_READ_ALL,
    PROJECT_PERMISSIONS,
)
from app.core.rate_limit import login_rate_limiter
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    AuditLog,
    Category,
    Notification,
    Permission,
    Project,
    ProjectMember,
    ProjectResource,
    Resource,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)
from app.services.errors import AuthorizationError, ConflictError
from app.services.projects import ProjectService
from conftest import make_category, make_resource, make_unique_suffix
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, delete, select, text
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
    session_factory = sessionmaker(bind=rt_engine, autoflush=False, expire_on_commit=False)
    dev_settings = Settings(_env_file=None, environment="development")

    def _override_db() -> Generator[Session, None, None]:
        db = session_factory()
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


def test_projects_api_end_to_end_and_concurrency(rt_engine: Engine, pg_engine: Engine) -> None:
    suffix = make_unique_suffix()
    password = "Makerspace-Strong-Password-2026!"

    user_ids: list = []
    role_ids: list = []
    created_perm_ids: list = []
    project_ids: list = []
    cat_ids: list = []
    res_ids: list = []

    try:
        with Session(rt_engine) as setup:
            student = User(
                email=f"student-{suffix}@example.com",
                full_name="Student Lead",
                password_hash=hash_password(password),
                is_active=True,
            )
            teammate = User(
                email=f"mate-{suffix}@example.com",
                full_name="Team Member",
                password_hash=hash_password(password),
                is_active=True,
            )
            outsider = User(
                email=f"outsider-{suffix}@example.com",
                full_name="Outsider Student",
                password_hash=hash_password(password),
                is_active=True,
            )
            admin = User(
                email=f"proj-admin-{suffix}@example.com",
                full_name="Project Admin",
                password_hash=hash_password(password),
                is_active=True,
            )
            student_role = Role(name=f"proj_student_{suffix}")
            admin_role = Role(name=f"proj_admin_{suffix}")
            setup.add_all([student, teammate, outsider, admin, student_role, admin_role])
            setup.flush()

            perm_map: dict[str, Permission] = {}
            for code in PROJECT_PERMISSIONS:
                p = setup.execute(select(Permission).where(Permission.code == code)).scalar_one_or_none()
                if p is None:
                    p = Permission(code=code)
                    setup.add(p)
                    setup.flush()
                    created_perm_ids.append(p.id)
                perm_map[code] = p

            setup.add(RolePermission(role_id=student_role.id, permission_id=perm_map[PERM_PROJECTS_CREATE].id))
            for code in (
                PERM_PROJECTS_CREATE,
                PERM_PROJECTS_READ_ALL,
                PERM_PROJECTS_APPROVE,
                PERM_PROJECTS_MANAGE,
            ):
                setup.add(RolePermission(role_id=admin_role.id, permission_id=perm_map[code].id))

            setup.add_all(
                [
                    UserRole(user_id=student.id, role_id=student_role.id),
                    UserRole(user_id=outsider.id, role_id=student_role.id),
                    UserRole(user_id=admin.id, role_id=admin_role.id),
                ]
            )

            cat = make_category(setup)
            tool = make_resource(setup, cat, resource_type="reusable_tool", on_hand_qty=Decimal(5))
            setup.commit()

            student_id, teammate_id, outsider_id, admin_id = (
                student.id,
                teammate.id,
                outsider.id,
                admin.id,
            )
            user_ids = [student_id, teammate_id, outsider_id, admin_id]
            role_ids = [student_role.id, admin_role.id]
            cat_ids = [cat.id]
            res_ids = [tool.id]

        student_client = _make_client(rt_engine)
        student_headers = _login(student_client, f"student-{suffix}@example.com", password)

        outsider_client = _make_client(rt_engine)
        outsider_headers = _login(outsider_client, f"outsider-{suffix}@example.com", password)

        admin_client = _make_client(rt_engine)
        admin_headers = _login(admin_client, f"proj-admin-{suffix}@example.com", password)

        # 1. Student creates project -> starts as 'proposed'
        code = f"PRJ-{suffix}"
        r_create = student_client.post(
            "/api/v1/projects",
            json={"code": code, "title": "Solar Rover", "objectives": "Build prototype"},
            headers=student_headers,
        )
        assert r_create.status_code == 201, r_create.text
        proj_id = r_create.json()["id"]
        project_ids.append(proj_id)
        assert r_create.json()["status"] == "proposed"
        assert r_create.json()["lead_id"] == str(student_id)

        # Duplicate code -> 409
        assert (
            student_client.post(
                "/api/v1/projects",
                json={"code": code, "title": "Dup"},
                headers=student_headers,
            ).status_code
            == 409
        )

        # CSRF enforced on mutation
        assert (
            student_client.post(
                "/api/v1/projects",
                json={"code": f"NOCSRF-{suffix}", "title": "No CSRF"},
                headers={"Origin": "http://localhost:5173"},
            ).status_code
            == 403
        )

        # Student cannot approve own project -> 403
        assert (
            student_client.post(
                f"/api/v1/projects/{proj_id}/approve",
                json={},
                headers=student_headers,
            ).status_code
            == 403
        )

        # Outsider cannot view or list student's project
        assert outsider_client.get(f"/api/v1/projects/{proj_id}").status_code == 403
        assert outsider_client.get(f"/api/v1/projects?q={suffix}").json()["total"] == 0

        # Admin can list and filter (LIKE-escaped)
        assert admin_client.get(f"/api/v1/projects?q={suffix}&status=proposed").json()["total"] == 1
        assert admin_client.get("/api/v1/projects?q=%").json()["total"] == 0

        # 2. Admin approves project -> active
        r_approve = admin_client.post(
            f"/api/v1/projects/{proj_id}/approve",
            json={"notes": "Approved for lab use"},
            headers=admin_headers,
        )
        assert r_approve.status_code == 200, r_approve.text
        assert r_approve.json()["status"] == "active"

        # Cannot approve twice -> 409
        assert (
            admin_client.post(
                f"/api/v1/projects/{proj_id}/approve",
                json={},
                headers=admin_headers,
            ).status_code
            == 409
        )

        # 3. Member management (lead adds teammate, cannot remove self lead, soft-removes teammate)
        r_add = student_client.post(
            f"/api/v1/projects/{proj_id}/members",
            json={"user_id": str(teammate_id), "role": "member"},
            headers=student_headers,
        )
        assert r_add.status_code == 201, r_add.text
        assert (
            student_client.post(
                f"/api/v1/projects/{proj_id}/members",
                json={"user_id": str(teammate_id), "role": "member"},
                headers=student_headers,
            ).status_code
            == 409
        )
        assert (
            student_client.delete(
                f"/api/v1/projects/{proj_id}/members/{student_id}",
                headers=student_headers,
            ).status_code
            == 409
        )

        # 4. Planned BOM resource management
        r_res_bad = student_client.post(
            f"/api/v1/projects/{proj_id}/resources",
            json={"resource_id": str(res_ids[0]), "planned_qty": "1.5"},
            headers=student_headers,
        )
        assert r_res_bad.status_code == 422

        r_res = student_client.post(
            f"/api/v1/projects/{proj_id}/resources",
            json={"resource_id": str(res_ids[0]), "planned_qty": "2", "notes": "Motors"},
            headers=student_headers,
        )
        assert r_res.status_code == 201, r_res.text
        assert (
            student_client.post(
                f"/api/v1/projects/{proj_id}/resources",
                json={"resource_id": str(res_ids[0]), "planned_qty": "1"},
                headers=student_headers,
            ).status_code
            == 409
        )
        r_res_upd = student_client.patch(
            f"/api/v1/projects/{proj_id}/resources/{res_ids[0]}",
            json={"planned_qty": "3", "notes": "Updated count"},
            headers=student_headers,
        )
        assert r_res_upd.status_code == 200
        assert Decimal(str(r_res_upd.json()["planned_qty"])) == Decimal(3)

        # Outsider cannot modify resources
        assert (
            outsider_client.patch(
                f"/api/v1/projects/{proj_id}/resources/{res_ids[0]}",
                json={"planned_qty": "9"},
                headers=outsider_headers,
            ).status_code
            == 403
        )

        # 5. Lead transfer and status transitions
        r_xfer = student_client.post(
            f"/api/v1/projects/{proj_id}/lead",
            json={"new_lead_id": str(teammate_id), "reason": "Handover"},
            headers=student_headers,
        )
        assert r_xfer.status_code == 200, r_xfer.text
        assert r_xfer.json()["lead_id"] == str(teammate_id)

        # Old lead can no longer remove members
        assert (
            student_client.post(
                f"/api/v1/projects/{proj_id}/members",
                json={"user_id": str(outsider_id), "role": "member"},
                headers=student_headers,
            ).status_code
            == 403
        )

        # Hold -> resume -> complete
        assert (
            admin_client.patch(
                f"/api/v1/projects/{proj_id}/status",
                json={"status": "on_hold"},
                headers=admin_headers,
            ).status_code
            == 200
        )
        assert (
            admin_client.patch(
                f"/api/v1/projects/{proj_id}/status",
                json={"status": "active"},
                headers=admin_headers,
            ).status_code
            == 200
        )
        r_done = admin_client.patch(
            f"/api/v1/projects/{proj_id}/status",
            json={"status": "completed"},
            headers=admin_headers,
        )
        assert r_done.status_code == 200
        assert r_done.json()["status"] == "completed"
        assert r_done.json()["completed_at"] is not None

        # Terminal project rejects further updates
        assert (
            admin_client.patch(
                f"/api/v1/projects/{proj_id}/status",
                json={"status": "active"},
                headers=admin_headers,
            ).status_code
            == 409
        )

        # 6. Admin self-approval block & concurrent approve vs reject on a proposed project
        r_admin_proj = admin_client.post(
            "/api/v1/projects",
            json={"code": f"ADM-{suffix}", "title": "Admin Project"},
            headers=admin_headers,
        )
        assert r_admin_proj.status_code == 201
        admin_proj_id = r_admin_proj.json()["id"]
        project_ids.append(admin_proj_id)
        with Session(rt_engine) as sess:
            with pytest.raises(AuthorizationError):
                ProjectService.approve_project(
                    sess, project_id=admin_proj_id, actor_id=admin_id
                )
            sess.rollback()

        r_race = student_client.post(
            "/api/v1/projects",
            json={"code": f"RACE-{suffix}", "title": "Race Project"},
            headers=student_headers,
        )
        assert r_race.status_code == 201
        race_id = r_race.json()["id"]
        project_ids.append(race_id)

        def _approve():
            with Session(rt_engine) as s:
                try:
                    ProjectService.approve_project(s, project_id=race_id, actor_id=admin_id)
                    s.commit()
                    return "approved"
                except ConflictError:
                    s.rollback()
                    return "conflict"

        def _reject():
            with Session(rt_engine) as s:
                try:
                    ProjectService.reject_project(
                        s, project_id=race_id, actor_id=admin_id, reason="Not feasible"
                    )
                    s.commit()
                    return "rejected"
                except ConflictError:
                    s.rollback()
                    return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_approve)
            f2 = pool.submit(_reject)
            outcomes = sorted([f1.result(), f2.result()])
        assert len([o for o in outcomes if o != "conflict"]) == 1
        assert outcomes.count("conflict") == 1
    finally:
        with Session(pg_engine) as cleanup:
            if project_ids:
                cleanup.execute(delete(ProjectResource).where(ProjectResource.project_id.in_(project_ids)))
                cleanup.execute(delete(ProjectMember).where(ProjectMember.project_id.in_(project_ids)))
                cleanup.execute(delete(Project).where(Project.id.in_(project_ids)))
            if res_ids:
                cleanup.execute(delete(Resource).where(Resource.id.in_(res_ids)))
            if cat_ids:
                cleanup.execute(delete(Category).where(Category.id.in_(cat_ids)))
            if user_ids:
                cleanup.execute(delete(Notification).where(Notification.recipient_id.in_(user_ids)))
                cleanup.execute(delete(AuditLog).where(AuditLog.actor_id.in_(user_ids)))
                cleanup.execute(delete(UserSession).where(UserSession.user_id.in_(user_ids)))
                cleanup.execute(delete(UserRole).where(UserRole.user_id.in_(user_ids)))
            if role_ids:
                cleanup.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
                cleanup.execute(delete(Role).where(Role.id.in_(role_ids)))
            if created_perm_ids:
                cleanup.execute(delete(Permission).where(Permission.id.in_(created_perm_ids)))
            if user_ids:
                cleanup.execute(delete(User).where(User.id.in_(user_ids)))
            cleanup.commit()
