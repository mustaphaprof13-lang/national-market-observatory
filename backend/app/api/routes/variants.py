from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.routes.auth import get_current_user
from app.db.session import SessionLocal
from app.models.catalog import Product, ProductVariant
from app.models.organization_user import OrganizationUser

router = APIRouter(prefix="/api/v1", tags=["Product variants"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class VariantInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    variant_name: str = Field(min_length=1, max_length=200)
    sku: str | None = Field(default=None, max_length=120)
    net_quantity: float | None = Field(default=None, gt=0, le=999999999)
    unit_code: str | None = Field(default=None, max_length=30)
    attributes: dict[str, str | int | float | bool] = Field(default_factory=dict)


def owned_product(product_id: UUID, organization_id: UUID, db: Session) -> Product:
    product = db.scalar(select(Product).where(
        Product.id == product_id, Product.organization_id == organization_id))
    if product is None:
        raise HTTPException(status_code=404, detail="المنتج غير موجود ضمن مؤسستك")
    if product.status != "published":
        raise HTTPException(status_code=409, detail="لا يمكن إدارة النسخ إلا لمنتج منشور ومعتمد")
    return product


def variant_data(item: ProductVariant):
    return {
        "id": str(item.id), "product_id": str(item.product_id),
        "variant_name": item.variant_name, "sku": item.sku,
        "net_quantity": float(item.net_quantity) if item.net_quantity is not None else None,
        "unit_code": item.unit_code, "attributes": item.attributes or {},
    }


def ensure_sku_available(sku: str | None, organization_id: UUID, db: Session,
                         except_variant_id: UUID | None = None):
    if not sku:
        return
    statement = select(ProductVariant).join(Product, Product.id == ProductVariant.product_id).where(
        Product.organization_id == organization_id,
        func.lower(func.btrim(ProductVariant.sku)) == func.lower(func.btrim(sku)))
    if except_variant_id:
        statement = statement.where(ProductVariant.id != except_variant_id)
    if db.scalar(statement):
        raise HTTPException(status_code=409, detail="رمز SKU مستخدم مسبقًا ضمن مؤسستك")


@router.get("/products/me/{product_id}/variants")
def list_variants(product_id: UUID, user: OrganizationUser = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    product = owned_product(product_id, user.organization_id, db)
    variants = db.scalars(select(ProductVariant).where(
        ProductVariant.product_id == product.id).order_by(ProductVariant.variant_name)).all()
    return {"success": True, "data": [variant_data(v) for v in variants],
            "meta": {"count": len(variants)}}


@router.post("/products/me/{product_id}/variants", status_code=status.HTTP_201_CREATED)
def create_variant(product_id: UUID, payload: VariantInput,
                   user: OrganizationUser = Depends(get_current_user), db: Session = Depends(get_db)):
    product = owned_product(product_id, user.organization_id, db)
    ensure_sku_available(payload.sku, user.organization_id, db)
    variant = ProductVariant(product_id=product.id, organization_id=product.organization_id,
        variant_name=payload.variant_name,
        sku=payload.sku or None, net_quantity=payload.net_quantity,
        unit_code=payload.unit_code or None, attributes=payload.attributes)
    db.add(variant)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="رمز SKU مستخدم مسبقًا ضمن مؤسستك") from exc
    db.refresh(variant)
    return {"success": True, "message": "تم تسجيل نسخة المنتج", "data": variant_data(variant)}


@router.patch("/products/me/{product_id}/variants/{variant_id}")
def update_variant(product_id: UUID, variant_id: UUID, payload: VariantInput,
                   user: OrganizationUser = Depends(get_current_user), db: Session = Depends(get_db)):
    product = owned_product(product_id, user.organization_id, db)
    variant = db.scalar(select(ProductVariant).where(
        ProductVariant.id == variant_id, ProductVariant.product_id == product.id))
    if variant is None:
        raise HTTPException(status_code=404, detail="نسخة المنتج غير موجودة ضمن هذا المنتج")
    ensure_sku_available(payload.sku, user.organization_id, db, variant.id)
    variant.organization_id = product.organization_id
    variant.variant_name = payload.variant_name
    variant.sku = payload.sku or None
    variant.net_quantity = payload.net_quantity
    variant.unit_code = payload.unit_code or None
    variant.attributes = payload.attributes
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="رمز SKU مستخدم مسبقًا ضمن مؤسستك") from exc
    db.refresh(variant)
    return {"success": True, "message": "تم تحديث نسخة المنتج", "data": variant_data(variant)}
