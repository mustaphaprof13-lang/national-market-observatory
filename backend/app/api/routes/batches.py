from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models.catalog import Batch, EvidenceRecord, Product, ProductVariant

router = APIRouter(prefix="/api/v1", tags=["Traceability"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _verification_payload(batch: Batch, variant: ProductVariant, product: Product, db: Session):
    evidence_records = db.scalars(
        select(EvidenceRecord)
        .where(
            EvidenceRecord.subject_type == "batch",
            EvidenceRecord.subject_id == batch.id,
            EvidenceRecord.verification_status == "verified",
        )
        .order_by(EvidenceRecord.created_at.desc())
    ).all()

    return {
        "success": True,
        "data": {
            "record_state": "record_found",
            "batch": {
                "id": str(batch.id),
                "batch_number": batch.batch_number,
                "production_date": batch.production_date.isoformat() if batch.production_date else None,
                "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None,
                "status": batch.status,
            },
            "product": {
                "id": str(product.id),
                "name": product.product_name,
                "country_of_origin": product.country_of_origin,
            },
            "variant": {
                "id": str(variant.id),
                "name": variant.variant_name,
                "net_quantity": float(variant.net_quantity) if variant.net_quantity is not None else None,
                "unit_code": variant.unit_code,
            },
            "verified_evidence": [
                {
                    "type": item.evidence_type,
                    "verified_at": item.created_at.isoformat() if item.created_at else None,
                }
                for item in evidence_records
            ],
        },
        "notice": "العثور على سجل إلكتروني لا يثبت وحده أصالة المنتج أو سلامته؛ يرجى قراءة حالة الدفعة والأدلة المعروضة.",
    }


def _published_batch_statement():
    return (
        select(Batch, ProductVariant, Product)
        .join(ProductVariant, Batch.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id)
        .where(Product.status == "published")
    )


@router.get("/batches/{batch_id}/verification")
def verify_batch(batch_id: UUID, db: Session = Depends(get_db)):
    record = db.execute(
        _published_batch_statement().where(Batch.id == batch_id)
    ).first()

    if record is None:
        raise HTTPException(status_code=404, detail="سجل الدفعة غير موجود أو المنتج غير منشور")

    batch, variant, product = record
    return _verification_payload(batch, variant, product, db)


@router.get("/batches/verification")
def verify_batch_by_number(
    batch_number: str = Query(min_length=1, max_length=150),
    db: Session = Depends(get_db),
):
    normalized_number = batch_number.strip()
    if not normalized_number:
        raise HTTPException(status_code=422, detail="رقم الدفعة مطلوب")

    records = db.execute(
        _published_batch_statement()
        .where(Batch.batch_number == normalized_number)
        .limit(2)
    ).all()

    if not records:
        raise HTTPException(status_code=404, detail="رقم الدفعة غير موجود أو المنتج غير منشور")
    if len(records) > 1:
        raise HTTPException(
            status_code=409,
            detail="رقم الدفعة مرتبط بأكثر من سجل؛ يرجى استخدام رمز التحقق الفريد",
        )

    batch, variant, product = records[0]
    return _verification_payload(batch, variant, product, db)
