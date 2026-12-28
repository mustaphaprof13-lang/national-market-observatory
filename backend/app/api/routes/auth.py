import re
import secrets
from datetime import datetime, timedelta, timezone
from app.models.auth_token import AuthActionToken
from app.core.email import send_account_email
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import require_admin
from app.db.session import SessionLocal
from app.models.organization import Organization
from app.models.organization_user import OrganizationUser
from app.models.account_audit import AccountAuditLog
from app.api.routes.account_recovery import issue_token, deliver_token, revoke_token

router = APIRouter(prefix="/api/v1/auth", tags=["Organization authentication"])
password_hasher = PasswordHash.recommended()
dummy_password_hash = password_hasher.hash(secrets.token_urlsafe(32))
bearer_scheme = HTTPBearer(auto_error=False)
TOKEN_ISSUER = "national-market-observatory"
TOKEN_AUDIENCE = "nmo-api"
ACCESS_TOKEN_MINUTES = 20


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class AccountRegistration(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    organization_id: UUID
    email: str = Field(min_length=6, max_length=320)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized):
            raise ValueError("يرجى إدخال بريد إلكتروني صالح")
        return normalized


class LoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    email: str = Field(min_length=6, max_length=320)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized):
            raise ValueError("يرجى إدخال بريد إلكتروني صالح")
        return normalized


class AccountReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(approved|rejected)$")


def create_access_token(user: OrganizationUser) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "ver": user.token_version,
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(minutes=ACCESS_TOKEN_MINUTES),
    }
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> OrganizationUser:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="رمز الدخول غير صالح أو منتهي الصلاحية",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.secret_key,
            algorithms=["HS256"],
            issuer=TOKEN_ISSUER,
            audience=TOKEN_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "iss", "aud", "ver"]},
        )
        user_id = UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise unauthorized

    user = db.scalar(
        select(OrganizationUser)
        .join(Organization, Organization.id == OrganizationUser.organization_id)
        .where(
            OrganizationUser.id == user_id,
            OrganizationUser.token_version == payload.get("ver"),
            OrganizationUser.status == "approved",
            Organization.status == "approved",
        )
    )
    if user is None:
        raise unauthorized
    return user


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_account(payload: AccountRegistration, db: Session = Depends(get_db)):
    organization = db.scalar(
        select(Organization).where(
            Organization.id == payload.organization_id,
            Organization.status == "approved",
        )
    )
    if organization is None:
        raise HTTPException(status_code=400, detail="يجب أن تكون المؤسسة معتمدة قبل إنشاء حساب لها")
    if db.scalar(select(OrganizationUser.id).where(OrganizationUser.email == payload.email)):
        raise HTTPException(status_code=400, detail="تعذر إتمام التسجيل؛ تحقق من البيانات أو استخدم مسار استعادة الحساب إذا كان لديك حساب سابق")
    user = OrganizationUser(
        organization_id=organization.id,
        email=payload.email,
        password_hash=password_hasher.hash(payload.password),
        role="organization_admin",
        status="pending",
    )
    db.add(user)
    try:
        db.flush()
        verification_token = issue_token(db, user, "email_verification", timedelta(hours=24))
        db.commit()
    except IntegrityError:
        db.rollback()
        # The unique email constraint is the final guard against concurrent
        # registrations that both pass the pre-insert existence check.
        raise HTTPException(status_code=400, detail="تعذر إتمام التسجيل؛ تحقق من البيانات أو استخدم مسار استعادة الحساب إذا كان لديك حساب سابق")
    db.refresh(user)
    try:
        deliver_token(user, verification_token, "email_verification")
    except RuntimeError:
        # The account remains pending; the public resend endpoint can retry delivery.
        # Revoke the committed token because its verification link was never delivered.
        revoke_token(db, verification_token)
        raise HTTPException(status_code=503, detail="تعذر إرسال رسالة التأكيد؛ أعد المحاولة عبر طلب إعادة الإرسال")
    return {
        "success": True,
        "message": "تم استلام طلب الحساب وإرسال رابط تأكيد البريد؛ لن يُفعّل قبل تأكيد البريد واعتماد الإدارة",
        "data": {"id": str(user.id), "email": user.email, "status": user.status},
    }


@router.post("/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalar(select(OrganizationUser).where(OrganizationUser.email == payload.email))
    stored_hash = user.password_hash if user is not None else dummy_password_hash
    password_valid = password_hasher.verify(payload.password, stored_hash)
    if user is None or not password_valid:
        raise HTTPException(status_code=401, detail="بيانات الدخول غير صحيحة")
    if not user.email_verified:
        raise HTTPException(status_code=403, detail="يرجى تأكيد البريد الإلكتروني قبل تسجيل الدخول")
    if user.status != "approved":
        raise HTTPException(status_code=403, detail="الحساب لم يُعتمد بعد أو تم تعطيله")
    organization = db.get(Organization, user.organization_id)
    if organization is None or organization.status != "approved":
        raise HTTPException(status_code=403, detail="المؤسسة المرتبطة بالحساب ليست معتمدة")
    return {
        "success": True,
        "token_type": "bearer",
        "access_token": create_access_token(user),
        "expires_in": ACCESS_TOKEN_MINUTES * 60,
    }


@router.get("/me")
def read_current_account(user: OrganizationUser = Depends(get_current_user)):
    return {
        "success": True,
        "data": {
            "id": str(user.id),
            "organization_id": str(user.organization_id),
            "email": user.email,
            "role": user.role,
            "status": user.status,
        },
    }


@router.get("/admin/pending", dependencies=[Depends(require_admin)])
def list_pending_accounts(db: Session = Depends(get_db)):
    rows = db.execute(
        select(OrganizationUser, Organization)
        .join(Organization, Organization.id == OrganizationUser.organization_id)
        .where(OrganizationUser.status == "pending")
        .order_by(OrganizationUser.created_at.asc())
        .limit(100)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(user.id),
                "organization_id": str(user.organization_id),
                "organization_name": organization.trade_name or organization.legal_name,
                "email": user.email,
                "role": user.role,
                "created_at": user.created_at.isoformat() if user.created_at else None,
            }
            for user, organization in rows
        ],
    }


@router.get("/admin/audit", dependencies=[Depends(require_admin)])
def list_account_review_audit(
    limit: int =  Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    records = db.scalars(
        select(AccountAuditLog)
        .order_by(AccountAuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "account_id": str(item.account_id),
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


@router.patch("/admin/{user_id}/review", dependencies=[Depends(require_admin)])
def review_account(
    user_id: UUID,
    payload: AccountReview,
    db: Session = Depends(get_db),
):
    # Serialize concurrent admin decisions for the same account. The waiting
    # reviewer rechecks pending status after the first transaction commits.
    user = db.scalar(
        select(OrganizationUser)
        .where(
            OrganizationUser.id == user_id,
            OrganizationUser.status == "pending",
        )
        .with_for_update()
    )
    if user is None:
        raise HTTPException(status_code=404, detail="طلب الحساب غير موجود أو سبق البت فيه")
    organization = db.get(Organization, user.organization_id)
    if organization is None or organization.status != "approved":
        raise HTTPException(status_code=409, detail="المؤسسة المرتبطة بالحساب ليست معتمدة")
    previous_status = user.status
    user.status = payload.status
    db.add(
        AccountAuditLog(
            account_id=user.id,
            actor="admin",
            action="account_review",
            previous_status=previous_status,
            new_status=payload.status,
        )
    )
    db.commit()
    return {
        "success": True,
        "message": "تم تحديث حالة الحساب",
        "data": {"id": str(user.id), "email": user.email, "status": user.status},
    }
