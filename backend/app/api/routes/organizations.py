import re
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import require_admin
from app.db.session import SessionLocal
from app.models.organization import Organization
from app.models.organization_audit import OrganizationAuditLog

router = APIRouter(prefix="/api/v1/organizations", tags=["Organizations"])

ALLOWED_TYPES = {
    "manufacturer",
    "importer",
    "distributor",
    "retailer",
    "laboratory",
    "service_provider",
    "other",
}


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class OrganizationSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    legal_name: str = Field(min_length=2, max_length=250)
    trade_name: str | None = Field(default=None, max_length=250)
    organization_type: str = Field(min_length=2, max_length=40)
    country_code: str = Field(default="DZ", min_length=2, max_length=2)

    @field_validator("organization_type")
    @classmethod
    def validate_organization_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ALLOWED_TYPES:
            raise ValueError("نوع المؤسسة غير مدعوم")
        return normalized

    @field_validator("country_code")
    @classmethod
    def validate_country_code(cls, value: str) -> str:
        normalized = value.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", normalized):
            raise ValueError("رمز الدولة يجب أن يتكون من حرفين")
        return normalized


class OrganizationReview(BaseModel):
    status: str = Field(pattern=r"^(approved|rejected)$")


@router.post("", status_code=status.HTTP_201_CREATED)
def submit_organization(payload: OrganizationSubmission, db: Session = Depends(get_db)):
    normalized_name = payload.legal_name.strip().lower()
    duplicate = db.scalar(
        select(Organization.id).where(
            func.lower(func.btrim(Organization.legal_name)) == normalized_name
        ).limit(1)
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="سبق تسجيل مؤسسة بهذا الاسم؛ يرجى التواصل مع إدارة المرصد",
        )

    organization = Organization(
        legal_name=payload.legal_name,
        trade_name=payload.trade_name or None,
        organization_type=payload.organization_type,
        country_code=payload.country_code,
        status="pending",
    )
    db.add(organization)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # The database unique index also protects concurrent submissions.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="سبق تسجيل مؤسسة بهذا الاسم؛ يرجى التواصل مع إدارة المرصد",
        )
    db.refresh(organization)

    return {
        "success": True,
        "message": "تم استلام طلب التسجيل وهو قيد المراجعة",
        "data": {
            "id": str(organization.id),
            "legal_name": organization.legal_name,
            "status": organization.status,
            "created_at": organization.created_at.isoformat() if organization.created_at else None,
        },
    }


@router.get("")
def list_approved_organizations(
    q: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    statement = select(Organization).where(Organization.status == "approved")
    if q:
        term = f"%{q.strip()}%"
        statement = statement.where(
            (Organization.legal_name.ilike(term))
            | (Organization.trade_name.ilike(term))
        )
    organizations = db.scalars(
        statement.order_by(Organization.legal_name).limit(limit).offset(offset)
    ).all()

    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "legal_name": item.legal_name,
                "trade_name": item.trade_name,
                "organization_type": item.organization_type,
                "country_code": item.country_code,
            }
            for item in organizations
        ],
        "meta": {"limit": limit, "offset": offset, "count": len(organizations)},
    }



@router.get("/admin/pending", dependencies=[Depends(require_admin)])
def list_pending_organizations(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    organizations = db.scalars(
        select(Organization)
        .where(Organization.status == "pending")
        .order_by(Organization.created_at.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "legal_name": item.legal_name,
                "trade_name": item.trade_name,
                "organization_type": item.organization_type,
                "country_code": item.country_code,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in organizations
        ],
        "meta": {"limit": limit, "offset": offset, "count": len(organizations)},
    }



@router.get("/admin/audit", dependencies=[Depends(require_admin)])
def list_organization_review_audit(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    records = db.scalars(
        select(OrganizationAuditLog)
        .order_by(OrganizationAuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "organization_id": str(item.organization_id),
                "actor": item.actor,
                "action": item.action,
                "previous_status": item.previous_status,
                "new_status": item.new_status,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in records
        ],
        "meta": {"limit": limit, "offset": offset, "count": len(records)},
    }



@router.patch("/{organization_id}/review", dependencies=[Depends(require_admin)])
def review_organization(
    organization_id: UUID,
    payload: OrganizationReview,
    db: Session = Depends(get_db),
):
    # Lock the pending row so concurrent admin decisions serialize. After the
    # first transaction commits, a waiting reviewer rechecks the status and
    # cannot create a second audit event or overwrite the final decision.
    organization = db.scalar(
        select(Organization)
        .where(
            Organization.id == organization_id,
            Organization.status == "pending",
        )
        .with_for_update()
    )
    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="طلب المؤسسة غير موجود أو سبق البت فيه",
        )

    previous_status = organization.status
    organization.status = payload.status
    db.add(
        OrganizationAuditLog(
            organization_id=organization.id,
            actor="admin",
            action="organization_review",
            previous_status=previous_status,
            new_status=payload.status,
        )
    )
    db.commit()
    db.refresh(organization)
    return {
        "success": True,
        "message": "تم تحديث حالة طلب المؤسسة",
        "data": {
            "id": str(organization.id),
            "legal_name": organization.legal_name,
            "status": organization.status,
        },
    }
