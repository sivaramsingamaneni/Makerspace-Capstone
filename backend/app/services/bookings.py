"""Transactional onsite machine booking service (Group B / X3, X4b)."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.bookings import BookingEvent, BookingExtension, MachineBooking
from app.models.catalog import Resource
from app.models.maintenance import MaintenanceRecord
from app.services.audit import record_audit_log
from app.services.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.services.guards import (
    assert_asset_bookable,
    lock_assets,
    require_active_resource,
    require_active_user,
    require_open_project,
)
from app.services.notifications import emit_notification

ACTIVE_BOOKING_STATUSES = ("approved", "checked_in")
ACTIVE_MAINTENANCE_STATUSES = ("planned", "in_progress")


def _ensure_no_booking_conflicts(
    session: Session,
    *,
    asset_id: uuid.UUID,
    start_time: datetime,
    end_time: datetime,
    exclude_booking_id: uuid.UUID | None = None,
) -> None:
    """Check half-open ``[start, end)`` overlap against active bookings and maintenance."""
    booking_stmt = select(MachineBooking.id).where(
        MachineBooking.asset_id == asset_id,
        MachineBooking.status.in_(ACTIVE_BOOKING_STATUSES),
        MachineBooking.start_time < end_time,
        MachineBooking.end_time > start_time,
    )
    if exclude_booking_id is not None:
        booking_stmt = booking_stmt.where(MachineBooking.id != exclude_booking_id)
    if session.execute(booking_stmt).first() is not None:
        raise ConflictError(
            f"Asset '{asset_id}' already has an overlapping active booking in this window."
        )

    maint_overlap = session.execute(
        select(MaintenanceRecord.id).where(
            MaintenanceRecord.asset_id == asset_id,
            MaintenanceRecord.status.in_(ACTIVE_MAINTENANCE_STATUSES),
            MaintenanceRecord.scheduled_start.is_not(None),
            MaintenanceRecord.scheduled_end.is_not(None),
            MaintenanceRecord.scheduled_start < end_time,
            MaintenanceRecord.scheduled_end > start_time,
        )
    ).first()
    if maint_overlap is not None:
        raise ConflictError(
            f"Asset '{asset_id}' has overlapping scheduled or in-progress maintenance."
        )


class BookingService:
    """Safe onsite machine booking creation and approval under ``resource_assets`` locks.

    Never commits independently and never swallows exceptions.
    """

    @staticmethod
    def create_booking(
        session: Session,
        *,
        booking_number: str,
        asset_id: uuid.UUID,
        user_id: uuid.UUID,
        start_time: datetime,
        end_time: datetime,
        project_id: uuid.UUID | None = None,
        purpose: str | None = None,
    ) -> MachineBooking:
        """Submit a pending onsite booking after locking and checking asset eligibility."""
        if not booking_number or not booking_number.strip():
            raise ValidationError("booking_number must be non-empty.")
        if end_time <= start_time:
            raise ValidationError("Booking end_time must be after start_time.")

        require_active_user(session, user_id, "Booking user")
        if project_id is not None:
            require_open_project(session, project_id)

        asset = lock_assets(session, [asset_id])[asset_id]
        parent_resource = session.execute(
            select(Resource).where(Resource.id == asset.resource_id)
        ).scalar_one()
        require_active_resource(parent_resource)
        assert_asset_bookable(asset, start_time=start_time, end_time=end_time)

        booking = MachineBooking(
            booking_number=booking_number.strip(),
            asset_id=asset.id,
            user_id=user_id,
            project_id=project_id,
            start_time=start_time,
            end_time=end_time,
            status="pending",
            purpose=purpose,
        )
        session.add(booking)
        session.flush()

        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=user_id,
                event_type="submitted",
                from_status=None,
                to_status="pending",
            )
        )
        record_audit_log(
            session,
            actor_id=user_id,
            action="booking.submitted",
            entity_type="machine_booking",
            entity_id=booking.id,
            after_data={
                "asset_id": str(asset.id),
                "status": "pending",
                "start_time": start_time.isoformat(),
                "end_time": end_time.isoformat(),
            },
        )
        return booking

    @staticmethod
    def approve_booking(
        session: Session,
        *,
        booking_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        comment: str | None = None,
    ) -> MachineBooking:
        """Approve a pending booking after locking the asset and verifying no conflicts."""
        require_active_user(session, reviewer_id, "Reviewer")

        booking_ref = session.execute(
            select(MachineBooking.id, MachineBooking.asset_id).where(
                MachineBooking.id == booking_id
            )
        ).one_or_none()
        if booking_ref is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")

        # Acquire common asset lock BEFORE reading mutable booking state / checking conflicts
        asset = lock_assets(session, [booking_ref.asset_id])[booking_ref.asset_id]
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one()

        if booking.status != "pending":
            raise ConflictError(f"Booking in status '{booking.status}' cannot be approved.")
        if reviewer_id == booking.user_id:
            raise ValidationError("Users cannot approve their own machine bookings.")
        if booking.project_id is not None:
            require_open_project(session, booking.project_id)

        parent_resource = session.execute(
            select(Resource).where(Resource.id == asset.resource_id)
        ).scalar_one()
        require_active_resource(parent_resource)
        assert_asset_bookable(asset, start_time=booking.start_time, end_time=booking.end_time)
        _ensure_no_booking_conflicts(
            session,
            asset_id=asset.id,
            start_time=booking.start_time,
            end_time=booking.end_time,
            exclude_booking_id=booking.id,
        )

        now = datetime.now(UTC)
        booking.status = "approved"
        booking.reviewed_by = reviewer_id
        booking.reviewed_at = now
        booking.review_comment = comment

        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=reviewer_id,
                event_type="approved",
                from_status="pending",
                to_status="approved",
            )
        )
        record_audit_log(
            session,
            actor_id=reviewer_id,
            action="booking.approved",
            entity_type="machine_booking",
            entity_id=booking.id,
            before_data={"status": "pending"},
            after_data={"status": "approved"},
            reason=comment,
        )
        emit_notification(
            session,
            recipient_id=booking.user_id,
            notification_type="booking_approved",
            title="Machine Booking Approved",
            message=f"Your booking '{booking.booking_number}' has been approved.",
            reference_type="machine_booking",
            reference_id=booking.id,
            dedupe_key=f"booking-approved:{booking.id}",
        )
        return booking

    @staticmethod
    def reject_booking(
        session: Session,
        *,
        booking_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        comment: str | None = None,
    ) -> MachineBooking:
        require_active_user(session, reviewer_id, "Reviewer")
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one_or_none()
        if booking is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")
        if booking.status != "pending":
            raise ConflictError(f"Booking in status '{booking.status}' cannot be rejected.")
        if reviewer_id == booking.user_id:
            raise AuthorizationError("Users cannot reject their own machine bookings.")

        booking.status = "rejected"
        booking.reviewed_by = reviewer_id
        booking.reviewed_at = datetime.now(UTC)
        booking.review_comment = comment
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=reviewer_id,
                event_type="rejected",
                from_status="pending",
                to_status="rejected",
            )
        )
        record_audit_log(
            session,
            actor_id=reviewer_id,
            action="booking.rejected",
            entity_type="machine_booking",
            entity_id=booking.id,
            before_data={"status": "pending"},
            after_data={"status": "rejected"},
            reason=comment,
        )
        emit_notification(
            session,
            recipient_id=booking.user_id,
            notification_type="booking_rejected",
            title="Machine Booking Rejected",
            message=f"Your booking '{booking.booking_number}' has been rejected.",
            reference_type="machine_booking",
            reference_id=booking.id,
            dedupe_key=f"booking-rejected:{booking.id}",
        )
        return booking

    @staticmethod
    def check_in_booking(
        session: Session,
        *,
        booking_id: uuid.UUID,
        staff_id: uuid.UUID,
    ) -> MachineBooking:
        require_active_user(session, staff_id, "Staff")
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one_or_none()
        if booking is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")
        if booking.status != "approved":
            raise ConflictError(f"Only 'approved' bookings can check in (got '{booking.status}').")

        booking.status = "checked_in"
        booking.checked_in_by = staff_id
        booking.checked_in_at = datetime.now(UTC)
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=staff_id,
                event_type="checked_in",
                from_status="approved",
                to_status="checked_in",
            )
        )
        record_audit_log(
            session,
            actor_id=staff_id,
            action="booking.checked_in",
            entity_type="machine_booking",
            entity_id=booking.id,
            before_data={"status": "approved"},
            after_data={"status": "checked_in"},
        )
        return booking

    @staticmethod
    def check_out_booking(
        session: Session,
        *,
        booking_id: uuid.UUID,
        staff_id: uuid.UUID,
    ) -> MachineBooking:
        require_active_user(session, staff_id, "Staff")
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one_or_none()
        if booking is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")
        if booking.status != "checked_in":
            raise ConflictError(
                f"Only 'checked_in' bookings can check out (got '{booking.status}')."
            )

        booking.status = "completed"
        booking.completed_at = datetime.now(UTC)
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=staff_id,
                event_type="completed",
                from_status="checked_in",
                to_status="completed",
            )
        )
        record_audit_log(
            session,
            actor_id=staff_id,
            action="booking.completed",
            entity_type="machine_booking",
            entity_id=booking.id,
            before_data={"status": "checked_in"},
            after_data={"status": "completed"},
        )
        return booking

    @staticmethod
    def cancel_booking(
        session: Session,
        *,
        booking_id: uuid.UUID,
        actor_id: uuid.UUID,
        reason: str | None = None,
    ) -> MachineBooking:
        require_active_user(session, actor_id, "Actor")
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one_or_none()
        if booking is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")
        if booking.status not in ("pending", "approved"):
            raise ConflictError(f"Booking in status '{booking.status}' cannot be cancelled.")

        prev = booking.status
        booking.status = "cancelled"
        booking.cancelled_at = datetime.now(UTC)
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=actor_id,
                event_type="cancelled",
                from_status=prev,
                to_status="cancelled",
            )
        )
        record_audit_log(
            session,
            actor_id=actor_id,
            action="booking.cancelled",
            entity_type="machine_booking",
            entity_id=booking.id,
            before_data={"status": prev},
            after_data={"status": "cancelled"},
            reason=reason,
        )
        emit_notification(
            session,
            recipient_id=booking.user_id,
            notification_type="booking_cancelled",
            title="Machine Booking Cancelled",
            message=f"Booking '{booking.booking_number}' has been cancelled.",
            reference_type="machine_booking",
            reference_id=booking.id,
            dedupe_key=f"booking-cancelled:{booking.id}",
        )
        return booking

    @staticmethod
    def mark_no_show(
        session: Session,
        *,
        booking_id: uuid.UUID,
        staff_id: uuid.UUID,
        comment: str | None = None,
    ) -> MachineBooking:
        require_active_user(session, staff_id, "Staff")
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one_or_none()
        if booking is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")
        if booking.status != "approved":
            raise ConflictError(
                f"Only 'approved' bookings can be marked no_show (got '{booking.status}')."
            )

        booking.status = "no_show"
        booking.no_show_marked_at = datetime.now(UTC)
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=staff_id,
                event_type="no_show",
                from_status="approved",
                to_status="no_show",
            )
        )
        record_audit_log(
            session,
            actor_id=staff_id,
            action="booking.no_show",
            entity_type="machine_booking",
            entity_id=booking.id,
            before_data={"status": "approved"},
            after_data={"status": "no_show"},
            reason=comment,
        )
        emit_notification(
            session,
            recipient_id=booking.user_id,
            notification_type="booking_no_show",
            title="Machine Booking No-Show",
            message=f"Booking '{booking.booking_number}' was marked as a no-show.",
            reference_type="machine_booking",
            reference_id=booking.id,
            dedupe_key=f"booking-no-show:{booking.id}",
        )
        return booking

    @staticmethod
    def request_extension(
        session: Session,
        *,
        booking_id: uuid.UUID,
        user_id: uuid.UUID,
        requested_end_time: datetime,
    ) -> BookingExtension:
        require_active_user(session, user_id, "User")
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_id).with_for_update()
        ).scalar_one_or_none()
        if booking is None:
            raise NotFoundError(f"Booking '{booking_id}' not found.")
        if booking.user_id != user_id:
            raise AuthorizationError("Only the booking owner can request an extension.")
        if booking.status not in ACTIVE_BOOKING_STATUSES:
            raise ConflictError(
                f"Extensions require an active booking (current: '{booking.status}')."
            )
        if requested_end_time <= booking.end_time:
            raise ValidationError("requested_end_time must be later than current end_time.")

        existing = session.execute(
            select(BookingExtension.id).where(
                BookingExtension.booking_id == booking.id,
                BookingExtension.status == "pending",
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError("A pending extension already exists for this booking.")

        ext = BookingExtension(
            booking_id=booking.id,
            requested_by=user_id,
            current_end_time=booking.end_time,
            requested_end_time=requested_end_time,
            status="pending",
        )
        session.add(ext)
        session.flush()
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=user_id,
                event_type="extension_requested",
                from_status=booking.status,
                to_status=booking.status,
            )
        )
        record_audit_log(
            session,
            actor_id=user_id,
            action="booking.extension_requested",
            entity_type="machine_booking",
            entity_id=booking.id,
            after_data={"requested_end_time": requested_end_time.isoformat()},
        )
        return ext

    @staticmethod
    def review_extension(
        session: Session,
        *,
        extension_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        approve: bool,
        comment: str | None = None,
    ) -> BookingExtension:
        require_active_user(session, reviewer_id, "Reviewer")
        ext_ref = session.execute(
            select(BookingExtension.id, BookingExtension.booking_id).where(
                BookingExtension.id == extension_id
            )
        ).one_or_none()
        if ext_ref is None:
            raise NotFoundError(f"Booking extension '{extension_id}' not found.")

        booking_ref = session.execute(
            select(MachineBooking.id, MachineBooking.asset_id).where(
                MachineBooking.id == ext_ref.booking_id
            )
        ).one()
        asset = lock_assets(session, [booking_ref.asset_id])[booking_ref.asset_id]
        booking = session.execute(
            select(MachineBooking).where(MachineBooking.id == booking_ref.id).with_for_update()
        ).scalar_one()
        ext = session.execute(
            select(BookingExtension).where(BookingExtension.id == extension_id).with_for_update()
        ).scalar_one()

        if ext.status != "pending":
            raise ConflictError(f"Extension in status '{ext.status}' cannot be reviewed.")
        if reviewer_id == ext.requested_by:
            raise AuthorizationError("Users cannot review their own booking extension.")

        now = datetime.now(UTC)
        if approve:
            if booking.status not in ACTIVE_BOOKING_STATUSES:
                raise ConflictError("Booking is no longer active.")
            parent_resource = session.execute(
                select(Resource).where(Resource.id == asset.resource_id)
            ).scalar_one()
            require_active_resource(parent_resource)
            _ensure_no_booking_conflicts(
                session,
                asset_id=asset.id,
                start_time=booking.start_time,
                end_time=ext.requested_end_time,
                exclude_booking_id=booking.id,
            )
            booking.end_time = ext.requested_end_time
            ext.status = "approved"
            event_type = "extension_approved"
        else:
            ext.status = "rejected"
            event_type = "extension_rejected"

        ext.reviewed_by = reviewer_id
        ext.reviewed_at = now
        ext.review_comment = comment
        session.add(
            BookingEvent(
                booking_id=booking.id,
                actor_id=reviewer_id,
                event_type=event_type,
                from_status=booking.status,
                to_status=booking.status,
            )
        )
        record_audit_log(
            session,
            actor_id=reviewer_id,
            action=f"booking.{event_type}",
            entity_type="machine_booking",
            entity_id=booking.id,
            after_data={
                "extension_id": str(ext.id),
                "status": ext.status,
                "end_time": booking.end_time.isoformat(),
            },
            reason=comment,
        )
        return ext
