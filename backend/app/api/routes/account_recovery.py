import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from pwdlib import PasswordHash

from app.core.config import settings
from app.core.email import send_account_email
from app.db.session import SessionLocal
from app.models.auth_token import AuthActionToken
from app.models.organization_user import OrganizationUser

router = APIRouter(prefix="/api/v1/auth", tags=["Email verification and account recovery"])
password_hasher = PasswordHash.recommended()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class RecoveryEmailRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    email: str = Field(min_length=6, max_length=320)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized):
            raise ValueError("يرجى إدخال بريد إلكتروني صالح")
        return normalized


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=128)


class PasswordResetRequest(TokenRequest):
    new_password: str = Field(min_length=12, max_length=128)


def issue_token(db: Session, user: OrganizationUser, purpose: str, lifetime: timedelta) -> str:
    raw = secrets.token_urlsafe(40)
    db.add(AuthActionToken(
        user_id=user.id,
        purpose=purpose,
        token_hash=hashlib.sha256(raw.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + lifetime,
    ))
    return raw


def revoke_token(db: Session, raw: str) -> None:
    """Invalidate a committed token when its delivery failed, so it cannot be used unseen."""
    digest = hashlib.sha256(raw.encode()).hexdigest()
    db.execute(
        update(AuthActionToken)
        .where(AuthActionToken.token_hash == digest, AuthActionToken.used_at.is_(None))
        .values(used_at=datetime.now(timezone.utc))
    )
    db.commit()


def deliver_token(user: OrganizationUser, raw: str, purpose: str) -> None:
    path = "verify-email" if purpose == "email_verification" else "reset-password"
    url = f"{settings.account_action_base_url.rstrip('/')}/{path}?token={raw}"
    if purpose == "email_verification":
        subject = "تأكيد البريد الإلكتروني — مرصد السوق الوطني"
        body = f"لتأكيد بريدك الإلكتروني، افتح الرابط التالي خلال 24 ساعة:\n{url}\n\nإذا لم تطلب إنشاء الحساب فتجاهل الرسالة."
    else:
        subject = "استعادة كلمة المرور — مرصد السوق الوطني"
        body = f"لإعادة تعيين كلمة المرور، افتح الرابط التالي خلال 30 دقيقة:\n{url}\n\nإذا لم تطلب ذلك فتجاهل الرسالة."
    send_account_email(user.email, subject, body)


def consume_token(db: Session, raw: str, purpose: str) -> AuthActionToken:
    digest = hashlib.sha256(raw.encode()).hexdigest()
    # Lock the token row so two concurrent requests cannot both consume
    # the same verification or password-reset token.
    record = db.scalar(
        select(AuthActionToken)
        .where(
            AuthActionToken.token_hash == digest,
            AuthActionToken.purpose == purpose,
            AuthActionToken.used_at.is_(None),
            AuthActionToken.expires_at > datetime.now(timezone.utc),
        )
        .with_for_update()
    )
    if record is None:
        raise HTTPException(status_code=400, detail="الرابط غير صالح أو منتهي الصلاحية أو سبق استخدامه")
    record.used_at = datetime.now(timezone.utc)
    return record


@router.post("/verify-email")
def verify_email(payload: TokenRequest, db: Session = Depends(get_db)):
    token = payload.token
    digest = hashlib.sha256(token.encode()).hexdigest()
    token_owner_id = db.scalar(select(AuthActionToken.user_id).where(
        AuthActionToken.token_hash == digest,
        AuthActionToken.purpose == "email_verification",
    ))
    if token_owner_id is None:
        # Preserve the standard invalid-token response without locking an account.
        consume_token(db, token, "email_verification")

    # Acquire the account lock before the token lock, matching resend's
    # account-first lock order. This serializes confirmation against resends.
    user = db.scalar(select(OrganizationUser).where(
        OrganizationUser.id == token_owner_id
    ).with_for_update())
    if user is None:
        raise HTTPException(status_code=400, detail="الحساب غير موجود")
    record = consume_token(db, token, "email_verification")
    user.email_verified = True
    db.commit()
    return {"success": True, "message": "تم تأكيد البريد الإلكتروني. يبقى الحساب خاضعًا لاعتماد الإدارة."}


@router.post("/verification/resend")
def resend_verification(payload: RecoveryEmailRequest, db: Session = Depends(get_db)):
    email = payload.email
    user = db.scalar(
        select(OrganizationUser)
        .where(OrganizationUser.email == email)
        .with_for_update()
    )
    if user is not None and not user.email_verified:
        # Only the newest resend link should remain usable.
        db.execute(update(AuthActionToken).where(
            AuthActionToken.user_id == user.id,
            AuthActionToken.purpose == "email_verification",
            AuthActionToken.used_at.is_(None),
        ).values(used_at=datetime.now(timezone.utc)))
        raw = issue_token(db, user, "email_verification", timedelta(hours=24))
        db.commit()
        try:
            deliver_token(user, raw, "email_verification")
        except RuntimeError:
            # Keep the public response indistinguishable for known and unknown
            # addresses, even when verification mail delivery fails.
            revoke_token(db, raw)
    return {"success": True, "message": "إذا كان الحساب موجودًا ويحتاج إلى تأكيد، فستُرسل رسالة إلى بريده."}


@router.post("/password-reset/request")
def request_password_reset(payload: RecoveryEmailRequest, db: Session = Depends(get_db)):
    email = payload.email
    user = db.scalar(
        select(OrganizationUser)
        .where(OrganizationUser.email == email)
        .with_for_update()
    )
    if user is not None:
        # Serialize reset requests for the same account. A concurrent request
        # waits for this row lock, then revokes the token issued by its predecessor.
        # Keep only the newest outstanding reset link usable for this account.
        db.execute(update(AuthActionToken).where(
            AuthActionToken.user_id == user.id,
            AuthActionToken.purpose == "password_reset",
            AuthActionToken.used_at.is_(None),
        ).values(used_at=datetime.now(timezone.utc)))
        raw = issue_token(db, user, "password_reset", timedelta(minutes=30))
        db.commit()
        try:
            deliver_token(user, raw, "password_reset")
        except RuntimeError:
            # Keep the public response indistinguishable for known and unknown
            # addresses, even when mail delivery fails.
            revoke_token(db, raw)
    return {"success": True, "message": "إذا كان البريد مسجلًا، فستُرسل إليه تعليمات الاستعادة."}


@router.post("/password-reset/confirm")
def confirm_password_reset(payload: PasswordResetRequest, db: Session = Depends(get_db)):
    digest = hashlib.sha256(payload.token.encode()).hexdigest()
    token_owner_id = db.scalar(select(AuthActionToken.user_id).where(
        AuthActionToken.token_hash == digest,
        AuthActionToken.purpose == "password_reset",
    ))
    if token_owner_id is None:
        # Preserve the standard invalid-token response without locking an account.
        consume_token(db, payload.token, "password_reset")

    # Lock the account first, matching the request endpoint lock order. This
    # serializes reset issuance and confirmation without token/account deadlocks.
    user = db.scalar(select(OrganizationUser).where(
        OrganizationUser.id == token_owner_id
    ).with_for_update())
    if user is None:
        raise HTTPException(status_code=400, detail="الحساب غير موجود")
    record = consume_token(db, payload.token, "password_reset")
    user.password_hash = password_hasher.hash(payload.new_password)
    # Invalidate every previously issued bearer token immediately after a password reset.
    user.token_version += 1
    db.execute(update(AuthActionToken).where(
        AuthActionToken.user_id == user.id,
        AuthActionToken.used_at.is_(None),
    ).values(used_at=datetime.now(timezone.utc)))
    db.commit()
    return {"success": True, "message": "تم تغيير كلمة المرور. يمكنك تسجيل الدخول الآن."}
