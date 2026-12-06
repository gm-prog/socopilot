"""Normalized alert query and workflow API.

The alert workflow endpoints are the analyst-facing surface of the product:
listing, detail, assignment, lifecycle, notes and audit history. Every read
and every mutation in this module is scoped to the authenticated caller's
tenant, and every meaningful mutation writes an audit row through
``app.services.audit`` inside the same transaction as the change itself.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import and_, func, select

from app.core.dependencies import CurrentUserDep, DbSession, WriteUserDep
from app.db.models.alert_ioc import AlertIOC
from app.db.models.audit import AuditLog
from app.db.models.normalized_alert import NormalizedAlert
from app.db.models.raw_event import RawEvent
from app.db.models.user import User
from app.db.repositories.ingest import AlertRepository
from app.schemas.alerts import (
    AlertDetail,
    AlertListResponse,
    AlertSummary,
    AssigneeListResponse,
    AssigneeResponse,
    AuditEventResponse,
    AuditListResponse,
)
from app.schemas.phase2 import AlertWorkflowUpdate, IOCResponse
from app.services import audit

router = APIRouter(prefix="/alerts", tags=["alerts"])

#: Lifecycle states the workflow supports. Transitions are not restricted:
#: an analyst must be able to move an alert to any supported state.
SUPPORTED_LIFECYCLE_STATES: tuple[str, ...] = (
    "new",
    "triaged",
    "investigating",
    "contained",
    "resolved",
    "false_positive",
)

#: Terminal lifecycle states. Entering one stamps ``closed_at``; leaving one
#: clears it again.
TERMINAL_LIFECYCLE_STATES: tuple[str, ...] = ("resolved", "false_positive")

#: Roles that may hold an alert assignment. Only users who are allowed to
#: work an alert at all (the write roles enforced by ``WriteUserDep``) can
#: be assigned one.
ASSIGNABLE_ROLES: tuple[str, ...] = ("analyst", "lead", "admin")


@router.get("", response_model=AlertListResponse)
async def list_alerts(
    current_user: CurrentUserDep,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    severity: str | None = None,
    status: str | None = None,
    lifecycle_state: str | None = None,
) -> AlertListResponse:
    repo = AlertRepository(db)
    alerts, total = await repo.list_alerts(
        current_user.tenant_id,
        page=page,
        page_size=page_size,
        severity=severity,
        status=status,
        lifecycle_state=lifecycle_state,
    )
    emails = await _assignee_emails(
        db, current_user.tenant_id, [a.assigned_to for a in alerts]
    )
    items: list[AlertSummary] = []
    for alert in alerts:
        summary = AlertSummary.model_validate(alert)
        summary.assigned_to_email = (
            emails.get(alert.assigned_to) if alert.assigned_to else None
        )
        items.append(summary)
    return AlertListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/assignees", response_model=AssigneeListResponse)
async def list_alert_assignees(
    current_user: CurrentUserDep,
    db: DbSession,
) -> AssigneeListResponse:
    """Active, same-tenant users an alert may be assigned to.

    Declared before ``/{alert_id}`` on purpose: a static path segment must
    never be captured by the dynamic alert-id route.

    Only the fields the selector needs are returned -- id, email and role.
    Password hashes, tokens and other account internals are never exposed.
    """
    result = await db.execute(
        select(User)
        .where(
            User.tenant_id == current_user.tenant_id,
            User.is_active.is_(True),
            User.role.in_(ASSIGNABLE_ROLES),
        )
        .order_by(User.email.asc())
    )
    users = result.scalars().all()
    return AssigneeListResponse(
        items=[
            AssigneeResponse(id=user.id, email=user.email, role=user.role)
            for user in users
        ]
    )


@router.get("/{alert_id}", response_model=AlertDetail)
async def get_alert(
    alert_id: UUID,
    current_user: CurrentUserDep,
    db: DbSession,
) -> AlertDetail:
    repo = AlertRepository(db)
    alert = await repo.get_alert(current_user.tenant_id, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return await _build_alert_detail(alert, current_user, db)


@router.get("/{alert_id}/audit", response_model=AuditListResponse)
async def list_alert_audit(
    alert_id: UUID,
    current_user: CurrentUserDep,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
) -> AuditListResponse:
    """Chronological workflow history of one normalized alert.

    The alert is resolved tenant-scoped first, so a caller cannot read the
    audit trail of an alert belonging to another tenant (the answer is 404,
    exactly as for the alert itself). The query itself is filtered by
    tenant, resource type and resource id, so unrelated resources and other
    tenants' events are never returned.
    """
    repo = AlertRepository(db)
    alert = await repo.get_alert(current_user.tenant_id, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")

    filters = (
        AuditLog.tenant_id == current_user.tenant_id,
        AuditLog.resource_type == audit.NORMALIZED_ALERT_RESOURCE,
        AuditLog.resource_id == alert_id,
    )

    total = (
        await db.execute(select(func.count()).select_from(AuditLog).where(*filters))
    ).scalar_one()

    rows = (
        await db.execute(
            select(AuditLog, User.email)
            .outerjoin(
                User,
                and_(
                    User.id == AuditLog.actor_id,
                    User.tenant_id == AuditLog.tenant_id,
                ),
            )
            .where(*filters)
            # created_at alone is not unique: the id tiebreaker keeps the
            # order deterministic for events written in the same transaction.
            .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    items = [
        AuditEventResponse(
            id=entry.id,
            action=entry.action,
            resource_type=entry.resource_type,
            resource_id=entry.resource_id,
            actor_id=entry.actor_id,
            actor_email=actor_email,
            # Read-side projection: the write path already sanitises the
            # metadata, but audit rows can also come from an older writer or
            # a legacy row. Re-applying the sanitiser on read means a stored
            # key such as "note", "payload" or "api_key" can never be
            # handed to a client, whatever wrote the row.
            metadata=audit.safe_audit_metadata(entry.metadata_),
            created_at=entry.created_at,
        )
        for entry, actor_email in rows
    ]
    return AuditListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.patch("/{alert_id}", response_model=AlertDetail)
async def update_alert_workflow(
    alert_id: UUID,
    body: AlertWorkflowUpdate,
    current_user: WriteUserDep,
    db: DbSession,
) -> AlertDetail:
    """Apply an analyst workflow change to one alert.

    Contract
    --------
    * The alert is loaded by id **and** tenant, so another tenant's alert
      is invisible (404), never writable.
    * ``readonly`` callers are rejected by ``WriteUserDep`` before this
      handler runs.
    * An empty payload is rejected: there is nothing to audit and nothing
      to persist.
    * ``assigned_to`` distinguishes three cases -- omitted (unchanged),
      ``null`` (unassign) and a user id (assign/reassign). Only an active
      user of the caller's own tenant is accepted; every other case is
      answered with the same 404 so the endpoint cannot be used to probe
      for the existence of users in other tenants.
    * Only meaningful changes are persisted and audited: a request that
      does not actually change anything produces no audit row.
    * The audit rows are written by ``app.services.audit`` in the same
      transaction as the change. If the audit write fails, the change is
      rolled back with it.
    * The alert row is locked (``SELECT ... FOR UPDATE``) before the
      previous state is read. Two analysts mutating the same alert are
      therefore serialised: the second writer blocks until the first
      transaction ends and then reads the committed row, so the recorded
      transition chain reflects what really happened instead of two
      transitions claiming the same stale "from" value.
    """
    repo = AlertRepository(db)
    # Mutation-only read: the row lock is what serialises concurrent
    # workflow changes. It carries the same tenant predicate as the plain
    # read, so a foreign alert is still a 404.
    alert = await repo.get_alert_for_update(current_user.tenant_id, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found")

    supplied = body.model_fields_set
    if not supplied:
        raise HTTPException(status_code=400, detail="No workflow fields supplied")

    now = datetime.now(UTC)
    events: list[tuple[str, dict]] = []

    # -- lifecycle ---------------------------------------------------------
    if "lifecycle_state" in supplied and body.lifecycle_state is not None:
        new_state = body.lifecycle_state
        if new_state not in SUPPORTED_LIFECYCLE_STATES:  # pragma: no cover
            # Defence in depth: the schema pattern rejects this first.
            raise HTTPException(
                status_code=400, detail=f"Unsupported lifecycle state: {new_state}"
            )
        previous_state = alert.lifecycle_state
        if new_state != previous_state:
            alert.lifecycle_state = new_state
            if new_state in TERMINAL_LIFECYCLE_STATES:
                alert.closed_at = now
            elif previous_state in TERMINAL_LIFECYCLE_STATES:
                # Reopened: the alert is no longer closed.
                alert.closed_at = None
            events.append(
                (
                    audit.ACTION_LIFECYCLE_CHANGED,
                    {"from": previous_state, "to": new_state},
                )
            )

    # -- assignment --------------------------------------------------------
    if "assigned_to" in supplied:
        requested = body.assigned_to
        if requested is None:
            if alert.assigned_to is not None:
                previous_assignee = alert.assigned_to
                alert.assigned_to = None
                # Unassignment clears the stamp: an unassigned alert has no
                # assignment time.
                alert.assigned_at = None
                events.append(
                    (
                        audit.ACTION_UNASSIGNED,
                        {"previous_assignee_id": str(previous_assignee)},
                    )
                )
        else:
            # assigned_to is a bare FK to users.id with no tenant constraint,
            # so it is resolved here rather than trusted. An unknown id would
            # otherwise reach the database and surface as an IntegrityError/500;
            # a valid but foreign-tenant or deactivated user would be accepted
            # silently.
            assignee = (
                await db.execute(
                    select(User).where(
                        User.id == requested,
                        User.tenant_id == current_user.tenant_id,
                        User.is_active.is_(True),
                        User.role.in_(ASSIGNABLE_ROLES),
                    )
                )
            ).scalar_one_or_none()
            if assignee is None:
                # Deliberately indistinguishable from "no such user" so the
                # endpoint does not confirm the existence of users in other
                # tenants.
                raise HTTPException(status_code=404, detail="Assignee not found")
            previous_assignee = alert.assigned_to
            if previous_assignee != assignee.id:
                alert.assigned_to = assignee.id
                alert.assigned_at = now
                if previous_assignee is None:
                    events.append(
                        (
                            audit.ACTION_ASSIGNED,
                            {"assignee_id": str(assignee.id)},
                        )
                    )
                else:
                    events.append(
                        (
                            audit.ACTION_REASSIGNED,
                            {
                                "from_assignee_id": str(previous_assignee),
                                "to_assignee_id": str(assignee.id),
                            },
                        )
                    )

    # -- tags --------------------------------------------------------------
    if "tags" in supplied:
        new_tags = list(body.tags) if body.tags is not None else []
        previous_tags = list(alert.tags or [])
        if new_tags != previous_tags:
            alert.tags = new_tags
            events.append(
                (
                    audit.ACTION_TAGS_CHANGED,
                    {"from_count": len(previous_tags), "to_count": len(new_tags)},
                )
            )

    # -- analyst notes -----------------------------------------------------
    if "analyst_notes" in supplied:
        new_notes = body.analyst_notes
        previous_notes = alert.analyst_notes or ""
        if (new_notes or "") != previous_notes:
            alert.analyst_notes = new_notes
            # Only the size of the change is recorded: the note body itself
            # must never end up in the audit trail.
            events.append(
                (
                    audit.ACTION_NOTES_CHANGED,
                    {"from_length": len(previous_notes), "to_length": len(new_notes or "")},
                )
            )

    if events:
        # Flush the mutation first so a failing audit insert rolls the
        # change back instead of leaving it behind without its audit row.
        await db.flush()
        for action, metadata in events:
            await audit.record_audit_event(
                db,
                tenant_id=current_user.tenant_id,
                actor_id=current_user.id,
                action=action,
                resource_type=audit.NORMALIZED_ALERT_RESOURCE,
                resource_id=alert_id,
                metadata=metadata,
            )

    # The response is built by the shared detail route so that the read and
    # the write path cannot drift apart (and so the tenant predicate is
    # applied in exactly one place).
    return await get_alert(alert_id, current_user, db)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def _assignee_emails(
    db: DbSession,
    tenant_id: UUID,
    user_ids: list[UUID | None],
) -> dict[UUID, str]:
    """Map user ids to e-mail addresses, restricted to the caller's tenant."""
    wanted = {user_id for user_id in user_ids if user_id is not None}
    if not wanted:
        return {}
    rows = (
        await db.execute(
            select(User.id, User.email).where(
                User.id.in_(wanted),
                User.tenant_id == tenant_id,
            )
        )
    ).all()
    return {row[0]: row[1] for row in rows}


async def _build_alert_detail(
    alert: NormalizedAlert,
    current_user: User,
    db: DbSession,
) -> AlertDetail:
    """Assemble the alert detail payload (raw payload + IOCs included)."""
    raw_payload = None
    if alert.raw_event_id:
        # The alert was already loaded tenant-scoped, but the raw event is
        # reached by id from a column on that alert and carries its own
        # tenant_id. Without re-scoping here, a mis-associated raw_event_id
        # would expose another tenant's raw SIEM payload.
        result = await db.execute(
            select(RawEvent).where(
                RawEvent.id == alert.raw_event_id,
                RawEvent.tenant_id == current_user.tenant_id,
            )
        )
        raw = result.scalar_one_or_none()
        if raw:
            raw_payload = raw.payload

    ioc_result = await db.execute(
        select(AlertIOC).where(
            AlertIOC.alert_id == alert.id,
            AlertIOC.tenant_id == current_user.tenant_id,
        )
    )
    iocs = [IOCResponse.model_validate(i) for i in ioc_result.scalars().all()]

    detail = AlertDetail.model_validate(alert)
    detail.raw_payload = raw_payload
    detail.iocs = iocs
    emails = await _assignee_emails(db, current_user.tenant_id, [alert.assigned_to])
    detail.assigned_to_email = emails.get(alert.assigned_to) if alert.assigned_to else None
    return detail
