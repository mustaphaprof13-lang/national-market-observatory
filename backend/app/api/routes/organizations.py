import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.organization import Organization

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


@router.post("", status_code=status.HTTP_201_CREATED)
def submit_organization(payload: OrganizationSubmission, db: Session = Depends(get_db)):
    duplicate = db.scalar(
        select(Organization.id).where(
            func.lower(Organization.legal_name) == payload.legal_name.lower()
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
    db.commit()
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
