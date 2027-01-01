import secrets

from fastapi import Header, HTTPException, status

from app.core.config import settings


def require_admin(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")):
    configured_key = settings.admin_api_key
    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="لم يتم إعداد مفتاح الإدارة في بيئة الخادم",
        )
    # compare_digest accepts only ASCII strings; compare UTF-8 bytes so a
    # non-ASCII invalid header is rejected normally instead of raising 500.
    supplied = x_admin_key.encode("utf-8") if x_admin_key else b""
    expected = configured_key.encode("utf-8")
    if not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="مفتاح الإدارة غير صالح",
        )
