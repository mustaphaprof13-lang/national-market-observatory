from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.security import require_admin
from app.api.routes.auth import get_current_user
from app.models.organization_user import OrganizationUser
from app.db.session import SessionLocal
from app.models.catalog import Category, Product, ProductVariant
from app.models.organization import Organization
from app.models.product_audit import ProductAuditLog

router = APIRouter(prefix="/api/v1", tags=["Catalog"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class ProductSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    organization_id: UUID
    category_id: UUID
    product_name: str = Field(min_length=2, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    country_of_origin: str | None = Field(default=None, min_length=2, max_length=2)

    @field_validator("country_of_origin")
    @classmethod
    def normalize_country_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.upper()
        if not normalized.isalpha() or len(normalized) != 2 or not normalized.isascii():
            raise ValueError("رمز بلد المنشأ يجب أن يتكون من حرفين لاتينيين")
        return normalized


class OrganizationProductSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    category_id: UUID
    product_name: str = Field(min_length=2, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    country_of_origin: str | None = Field(default=None, min_length=2, max_length=2)

    @field_validator("country_of_origin")
    @classmethod
    def normalize_country_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.upper()
        if not normalized.isalpha() or len(normalized) != 2 or not normalized.isascii():
            raise ValueError("رمز بلد المنشأ يجب أن يتكون من حرفين لاتينيين")
        return normalized


class ProductReview(BaseModel):
    status: str = Field(pattern=r"^(published|rejected)$")


def product_payload(product: Product, variants: list[ProductVariant] | None = None):
    return {
        "id": str(product.id),
        "category_id": str(product.category_id),
        "organization_id": str(product.organization_id) if product.organization_id else None,
        "product_name": product.product_name,
        "description": product.description,
        "country_of_origin": product.country_of_origin,
        "status": product.status,
        "created_at": product.created_at.isoformat() if product.created_at else None,
        "variants": [
            {
                "id": str(item.id),
                "variant_name": item.variant_name,
                "sku": item.sku,
                "net_quantity": float(item.net_quantity) if item.net_quantity is not None else None,
                "unit_code": item.unit_code,
                "attributes": item.attributes or {},
            }
            for item in (variants or [])
        ],
    }


@router.get("/categories")
def list_categories(db: Session = Depends(get_db)):
    categories = db.scalars(select(Category).order_by(Category.name_ar)).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "code": item.code,
                "name_ar": item.name_ar,
                "name_fr": item.name_fr,
                "name_en": item.name_en,
            }
            for item in categories
        ],
    }


@router.get("/products/admin/pending", dependencies=[Depends(require_admin)])
def list_pending_products(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    products = db.scalars(
        select(Product)
        .where(Product.status == "pending")
        .order_by(Product.created_at.asc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [product_payload(item) for item in products],
        "meta": {"limit": limit, "offset": offset, "count": len(products)},
    }


@router.post("/products/admin/submit", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin)])
def submit_product(payload: ProductSubmission, db: Session = Depends(get_db)):
    organization = db.scalar(
        select(Organization).where(
            Organization.id == payload.organization_id,
            Organization.status == "approved",
        )
    )
    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="لا يمكن تسجيل منتج إلا لمؤسسة معتمدة",
        )
    category = db.get(Category, payload.category_id)
    if category is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="التصنيف غير موجود")

    product = Product(
        organization_id=organization.id,
        category_id=category.id,
        product_name=payload.product_name,
        description=payload.description or None,
        country_of_origin=payload.country_of_origin,
        status="pending",
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return {
        "success": True,
        "message": "تم استلام المنتج وهو قيد المراجعة",
        "data": product_payload(product),
    }


@router.get("/products/admin/audit", dependencies=[Depends(require_admin)])
def list_product_review_audit(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    records = db.scalars(
        select(ProductAuditLog)
        .order_by(ProductAuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "product_id": str(item.product_id),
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


@router.patch("/products/{product_id}/review", dependencies=[Depends(require_admin)])
def review_product(
    product_id: UUID,
    payload: ProductReview,
    db: Session = Depends(get_db),
):
    product = db.scalar(
        select(Product).where(Product.id == product_id, Product.status == "pending").with_for_update()
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="طلب المنتج غير موجود أو سبق البت فيه",
        )

    previous_status = product.status
    product.status = payload.status
    db.add(
        ProductAuditLog(
            product_id=product.id,
            actor="admin",
            action="product_review",
            previous_status=previous_status,
            new_status=payload.status,
        )
    )
    db.commit()
    db.refresh(product)
    return {
        "success": True,
        "message": "تم تحديث حالة المنتج",
        "data": {
            "id": str(product.id),
            "product_name": product.product_name,
            "status": product.status,
        },
    }


@router.post("/products/me", status_code=status.HTTP_201_CREATED)
def submit_organization_product(
    payload: OrganizationProductSubmission,
    user: OrganizationUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    organization = db.scalar(
        select(Organization).where(
            Organization.id == user.organization_id,
            Organization.status == "approved",
        )
    )
    if organization is None:
        raise HTTPException(status_code=403, detail="المؤسسة غير معتمدة أو موقوفة")
    category = db.get(Category, payload.category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="التصنيف غير موجود")

    product = Product(
        organization_id=organization.id,
        category_id=category.id,
        product_name=payload.product_name,
        description=payload.description or None,
        country_of_origin=payload.country_of_origin,
        status="pending",
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return {
        "success": True,
        "message": "تم استلام المنتج وهو قيد المراجعة الإدارية",
        "data": product_payload(product),
    }


@router.get("/products/me")
def list_organization_products(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: OrganizationUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    products = db.scalars(
        select(Product)
        .where(Product.organization_id == user.organization_id)
        .order_by(Product.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [product_payload(item) for item in products],
        "meta": {"limit": limit, "offset": offset, "count": len(products)},
    }


@router.get("/products/me/{product_id}")
def get_organization_product(
    product_id: UUID,
    user: OrganizationUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    product = db.scalar(
        select(Product).where(
            Product.id == product_id,
            Product.organization_id == user.organization_id,
        )
    )
    if product is None:
        raise HTTPException(status_code=404, detail="المنتج غير موجود ضمن مؤسستك")
    variants = db.scalars(
        select(ProductVariant)
        .where(ProductVariant.product_id == product.id)
        .order_by(ProductVariant.variant_name)
    ).all()
    return {"success": True, "data": product_payload(product, variants)}


@router.get("/products")
def list_products(
    category_id: UUID | None = None,
    q: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    approved_organization_ids = select(Organization.id).where(Organization.status == "approved")
    statement = select(Product).where(
        Product.status == "published",
        or_(
            Product.organization_id.is_(None),
            Product.organization_id.in_(approved_organization_ids),
        ),
    )
    if category_id:
        statement = statement.where(Product.category_id == category_id)
    if q:
        term = f"%{q.strip()}%"
        statement = statement.where(
            or_(Product.product_name.ilike(term), Product.description.ilike(term))
        )
    statement = statement.order_by(Product.created_at.desc()).limit(limit).offset(offset)
    products = db.scalars(statement).all()
    return {
        "success": True,
        "data": [product_payload(item) for item in products],
        "meta": {"limit": limit, "offset": offset, "count": len(products)},
    }


@router.get("/products/{product_id}")
def get_product(product_id: UUID, db: Session = Depends(get_db)):
    product = db.scalar(
        select(Product).where(
            Product.id == product_id,
            Product.status == "published",
            or_(
                Product.organization_id.is_(None),
                Product.organization_id.in_(
                    select(Organization.id).where(Organization.status == "approved")
                ),
            ),
        )
    )
    if product is None:
        raise HTTPException(status_code=404, detail="المنتج غير موجود أو غير منشور")

    variants = db.scalars(
        select(ProductVariant)
        .where(ProductVariant.product_id == product.id)
        .order_by(ProductVariant.variant_name)
    ).all()
    return {"success": True, "data": product_payload(product, variants)}
