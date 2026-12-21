from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.catalog import Category, Product, ProductVariant
from app.models.organization import Organization

router = APIRouter(prefix="/api/v1", tags=["Catalog"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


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
