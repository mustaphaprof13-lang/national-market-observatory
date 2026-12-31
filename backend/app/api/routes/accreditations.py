from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import require_admin
from app.db.session import SessionLocal
from app.models.organization import Organization
from app.models.accreditation import LaboratoryAccreditation
from app.models.accreditation_audit import AccreditationAuditLog

router = APIRouter(prefix="/api/v1/accreditations", tags=["Laboratory accreditations"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class AccreditationSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    organization_id: UUID
    accreditation_number: str = Field(min_length=2, max_length=120)
    accreditation_body: str = Field(min_length=2, max_length=250)
    scope: str = Field(min_length=5, max_length=5000)
    issue_date: date
    expiry_date: date

    @model_validator(mode="after")
    def validate_dates(self):
        if self.expiry_date < self.issue_date:
            raise ValueError("تاريخ انتهاء الاعتماد لا يمكن أن يسبق تاريخ إصداره")
        return self


class AccreditationReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(verified|rejected)$")


class AccreditationRevocation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    reason: str = Field(min_length=10, max_length=2000)


def _payload(item: LaboratoryAccreditation, organization: Organization):
    return {
        "id": str(item.id),
        "organization_id": str(organization.id),
        "laboratory_name": organization.trade_name or organization.legal_name,
        "accreditation_number": item.accreditation_number,
        "accreditation_body": item.accreditation_body,
        "scope": item.scope,
        "issue_date": item.issue_date.isoformat(),
        "expiry_date": item.expiry_date.isoformat(),
        "status": item.status,
        "revoked_at": item.revoked_at.isoformat() if item.revoked_at else None,
        "revocation_reason": item.revocation_reason,
        "is_current": item.status == "verified" and item.expiry_date >= date.today(),
    }


@router.post("/admin/submit", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
def submit_accreditation(payload: AccreditationSubmission, db: Session = Depends(get_db)):
    organization = db.get(Organization, payload.organization_id)
    if organization is None or organization.status != "approved":
        raise HTTPException(status_code=400, detail="يجب أن تكون المؤسسة معتمدة أولًا")
    if organization.organization_type != "laboratory":
        raise HTTPException(status_code=400, detail="يمكن تسجيل اعتماد مخبري للمؤسسات المصنفة مخبرًا فقط")
    duplicate = db.scalar(
        select(LaboratoryAccreditation.id).where(
            LaboratoryAccreditation.accreditation_number == payload.accreditation_number
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail="رقم الاعتماد مسجل مسبقًا")

    item = LaboratoryAccreditation(
        organization_id=organization.id,
        accreditation_number=payload.accreditation_number,
        accreditation_body=payload.accreditation_body,
        scope=payload.scope,
        issue_date=payload.issue_date,
        expiry_date=payload.expiry_date,
        status="pending",
    )
    db.add(item)
    db.flush()
    db.add(AccreditationAuditLog(
        accreditation_id=item.id,
        actor="admin",
        action="accreditation_submission",
        previous_status="new",
        new_status="pending",
    ))
    db.commit()
    db.refresh(item)
    return {
        "success": True,
        "message": "تم تسجيل الاعتماد وهو بانتظار التحقق الإداري",
        "data": _payload(item, organization),
    }


@router.get("/admin/pending", dependencies=[Depends(require_admin)])
def list_pending_accreditations(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(LaboratoryAccreditation, Organization)
        .join(Organization, LaboratoryAccreditation.organization_id == Organization.id)
        .where(LaboratoryAccreditation.status == "pending")
        .order_by(LaboratoryAccreditation.created_at.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [_payload(item, organization) for item, organization in rows],
        "meta": {"limit": limit, "offset": offset, "count": len(rows)},
    }


@router.patch("/{accreditation_id}/review", dependencies=[Depends(require_admin)])
def review_accreditation(
    accreditation_id: UUID,
    payload: AccreditationReview,
    db: Session = Depends(get_db),
):
    item = db.scalar(
        select(LaboratoryAccreditation).where(
            LaboratoryAccreditation.id == accreditation_id,
            LaboratoryAccreditation.status == "pending",
        ).with_for_update()
    )
    if item is None:
        raise HTTPException(status_code=404, detail="طلب الاعتماد غير موجود أو سبق البت فيه")
    organization = db.get(Organization, item.organization_id)
    if organization is None or organization.status != "approved":
        raise HTTPException(status_code=409, detail="المؤسسة لم تعد معتمدة")
    previous = item.status
    item.status = payload.status
    db.add(AccreditationAuditLog(
        accreditation_id=item.id,
        actor="admin",
        action="accreditation_review",
        previous_status=previous,
        new_status=payload.status,
    ))
    db.commit()
    db.refresh(item)
    return {"success": True, "message": "تم تحديث حالة الاعتماد", "data": _payload(item, organization)}


@router.patch("/{accreditation_id}/revoke", dependencies=[Depends(require_admin)])
def revoke_accreditation(
    accreditation_id: UUID,
    payload: AccreditationRevocation,
    db: Session = Depends(get_db),
):
    reason = payload.reason.strip()
    if len(reason) < 10:
        raise HTTPException(status_code=422, detail="يجب أن يوضح سبب السحب بما لا يقل عن 10 أحرف")
    item = db.scalar(
        select(LaboratoryAccreditation)
        .where(
            LaboratoryAccreditation.id == accreditation_id,
            LaboratoryAccreditation.status == "verified",
        )
        .with_for_update()
    )
    if item is None:
        raise HTTPException(status_code=404, detail="الاعتماد غير موجود أو ليس في حالة اعتماد سارية")
    organization = db.get(Organization, item.organization_id)
    previous = item.status
    item.status = "revoked"
    item.revoked_at = datetime.now(timezone.utc)
    item.revocation_reason = reason
    db.add(AccreditationAuditLog(
        accreditation_id=item.id,
        actor="admin",
        action="accreditation_revoked",
        previous_status=previous,
        new_status="revoked",
        reason=reason,
    ))
    db.commit()
    db.refresh(item)
    return {
        "success": True,
        "message": "تم سحب الاعتماد وإيقاف ظهوره في التحقق العام",
        "data": _payload(item, organization) if organization else None,
    }


@router.get("")
def list_current_accreditations(
    q: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    statement = (
        select(LaboratoryAccreditation, Organization)
        .join(Organization, LaboratoryAccreditation.organization_id == Organization.id)
        .where(
            LaboratoryAccreditation.status == "verified",
            LaboratoryAccreditation.expiry_date >= date.today(),
            Organization.status == "approved",
            Organization.organization_type == "laboratory",
        )
    )
    if q:
        term = f"%{q.strip()}%"
        statement = statement.where(
            Organization.legal_name.ilike(term)
            | Organization.trade_name.ilike(term)
            | LaboratoryAccreditation.accreditation_body.ilike(term)
        )
    rows = db.execute(
        statement.order_by(Organization.legal_name).limit(limit).offset(offset)
    ).all()
    return {
        "success": True,
        "data": [_payload(item, organization) for item, organization in rows],
        "meta": {"limit": limit, "offset": offset, "count": len(rows)},
    }


@router.get("/admin/audit", dependencies=[Depends(require_admin)])
def list_accreditation_audit(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    records = db.scalars(
        select(AccreditationAuditLog)
        .order_by(AccreditationAuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "accreditation_id": str(item.accreditation_id),
                "actor": item.actor,
                "action": item.action,
                "previous_status": item.previous_status,
                "new_status": item.new_status,
                "reason": item.reason,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in records
        ],
        "meta": {"limit": limit, "offset": offset, "count": len(records)},
    }
