from datetime import date
import hashlib
from io import BytesIO
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import require_admin
from app.db.session import SessionLocal
from app.models.accreditation import LaboratoryAccreditation
from app.models.batch_audit import BatchAuditLog
from app.models.catalog import Batch, EvidenceRecord, Product, ProductVariant
from app.models.organization import Organization
from app.core import evidence_storage

router = APIRouter(prefix="/api/v1/admin/reviews", tags=["Admin review"], dependencies=[Depends(require_admin)])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class BatchDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(registered|rejected)$")


class EvidenceDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(verified|rejected)$")


def audit(db: Session, batch_id: UUID, action: str, previous: str, new: str):
    db.add(BatchAuditLog(batch_id=batch_id, actor="admin", action=action,
                         previous_status=previous, new_status=new))


@router.get("/batches/pending")
def pending_batches(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                    db: Session = Depends(get_db)):
    rows = db.execute(select(Batch, ProductVariant, Product)
        .join(ProductVariant, Batch.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id)
        .where(Batch.status == "pending").order_by(Batch.id).limit(limit).offset(offset)).all()
    return {"success": True, "data": [{
        "id": str(b.id), "batch_number": b.batch_number, "production_date": b.production_date.isoformat() if b.production_date else None,
        "expiry_date": b.expiry_date.isoformat() if b.expiry_date else None, "product_id": str(p.id),
        "product_name": p.product_name, "variant_id": str(v.id), "variant_name": v.variant_name,
        "manufacturer_id": str(b.manufacturer_id) if b.manufacturer_id else None,
    } for b, v, p in rows], "meta": {"limit": limit, "offset": offset, "count": len(rows)}}


@router.patch("/batches/{batch_id}")
def decide_batch(batch_id: UUID, payload: BatchDecision, db: Session = Depends(get_db)):
    # Lock the pending batch so concurrent reviewers cannot both decide it.
    batch = db.scalar(select(Batch).where(Batch.id == batch_id, Batch.status == "pending").with_for_update())
    if batch is None:
        raise HTTPException(404, "الدفعة غير موجودة أو سبق البت فيها")
    variant = db.get(ProductVariant, batch.variant_id)
    product = db.get(Product, variant.product_id) if variant else None
    if payload.status == "registered":
        if product is None or product.status != "published":
            raise HTTPException(409, "لا يمكن اعتماد دفعة لمنتج غير منشور")
        if product.organization_id:
            org = db.get(Organization, product.organization_id)
            if org is None or org.status != "approved":
                raise HTTPException(409, "المؤسسة المرتبطة بالمنتج غير معتمدة")
        duplicate = db.scalar(select(Batch.id).join(ProductVariant, Batch.variant_id == ProductVariant.id)
            .join(Product, ProductVariant.product_id == Product.id)
            .where(func.lower(func.trim(Batch.batch_number)) == batch.batch_number.strip().lower(), Batch.status == "registered",
                   Batch.id != batch.id))
        if duplicate:
            raise HTTPException(409, "رقم الدفعة مستخدم بالفعل في سجل منشور؛ لا يمكن اعتماد سجل ملتبس")
    previous = batch.status
    batch.status = payload.status
    audit(db, batch.id, "admin_batch_review", previous, payload.status)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "رقم الدفعة مسجل مسبقًا؛ يجب أن يكون فريدًا بين الدفعات المعتمدة")
    return {"success": True, "data": {"id": str(batch.id), "batch_number": batch.batch_number, "status": batch.status}}


@router.get("/evidence/pending")
def pending_evidence(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                     db: Session = Depends(get_db)):
    rows = db.scalars(select(EvidenceRecord).where(EvidenceRecord.subject_type == "batch",
        EvidenceRecord.verification_status == "pending").order_by(EvidenceRecord.created_at)
        .limit(limit).offset(offset)).all()
    return {"success": True, "data": [{
        "id": str(e.id), "batch_id": str(e.subject_id), "evidence_type": e.evidence_type,
        "source_organization_id": str(e.source_organization_id) if e.source_organization_id else None,
        "has_file": bool(e.file_storage_key), "file_sha256": e.file_sha256,
        "file_content_type": e.file_content_type, "file_size_bytes": e.file_size_bytes,
        "submitted_at": e.created_at.isoformat() if e.created_at else None,
    } for e in rows], "meta": {"limit": limit, "offset": offset, "count": len(rows)}}


@router.get("/evidence/{evidence_id}/file")
def download_evidence_file(evidence_id: UUID, db: Session = Depends(get_db)):
    evidence = db.scalar(select(EvidenceRecord).where(
        EvidenceRecord.id == evidence_id,
        EvidenceRecord.subject_type == "batch",
    ))
    if evidence is None or not evidence.file_storage_key:
        raise HTTPException(404, "ملف الدليل غير موجود")
    try:
        content = evidence_storage.get_private_object(evidence.file_storage_key)
    except RuntimeError:
        raise HTTPException(503, "خدمة التخزين الخاص غير متاحة حاليًا")
    if evidence.file_sha256 and hashlib.sha256(content).hexdigest() != evidence.file_sha256:
        raise HTTPException(503, "تعذر التحقق من سلامة الملف المخزن")
    allowed_types = {"application/pdf", "image/jpeg", "image/png", "image/webp"}
    content_type = evidence.file_content_type if evidence.file_content_type in allowed_types else "application/octet-stream"
    extension = {
        "application/pdf": "pdf",
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
    }.get(content_type, "bin")
    return StreamingResponse(
        BytesIO(content),
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="evidence-{evidence.id}.{extension}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "Content-Length": str(len(content)),
        },
    )


@router.patch("/evidence/{evidence_id}")
def decide_evidence(evidence_id: UUID, payload: EvidenceDecision, db: Session = Depends(get_db)):
    # Serialize decisions for this evidence record and recheck pending state.
    evidence = db.scalar(select(EvidenceRecord).where(EvidenceRecord.id == evidence_id,
        EvidenceRecord.subject_type == "batch", EvidenceRecord.verification_status == "pending").with_for_update())
    if evidence is None:
        raise HTTPException(404, "الدليل غير موجود أو سبق البت فيه")
    batch = db.get(Batch, evidence.subject_id)
    if batch is None or batch.status != "registered":
        raise HTTPException(409, "يجب اعتماد الدفعة قبل مراجعة أدلتها")
    if payload.status == "verified":
        source = db.get(Organization, evidence.source_organization_id) if evidence.source_organization_id else None
        if evidence.source_organization_id and (source is None or source.status != "approved"):
            raise HTTPException(409, "جهة إصدار الدليل غير معتمدة")
        if evidence.evidence_type == "lab_report":
            if source is None or source.organization_type != "laboratory":
                raise HTTPException(409, "تقرير التحليل يجب أن يصدر عن مخبر معتمد")
            accreditation = db.scalar(select(LaboratoryAccreditation.id).where(
                LaboratoryAccreditation.organization_id == source.id,
                LaboratoryAccreditation.status == "verified",
                LaboratoryAccreditation.expiry_date >= date.today()))
            if accreditation is None:
                raise HTTPException(409, "اعتماد المخبر غير ساري المفعول")
    previous = evidence.verification_status
    evidence.verification_status = payload.status
    audit(db, batch.id, "admin_evidence_review", previous, payload.status)
    db.commit()
    return {"success": True, "data": {"id": str(evidence.id), "batch_id": str(batch.id),
                                      "verification_status": evidence.verification_status}}


@router.get("/audit")
def review_audit(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db)):
    rows = db.scalars(select(BatchAuditLog).where(BatchAuditLog.action.in_(
        ["admin_batch_review", "admin_evidence_review"])).order_by(BatchAuditLog.created_at.desc())
        .limit(limit).offset(offset)).all()
    return {"success": True, "data": [{"id": str(x.id), "batch_id": str(x.batch_id), "actor": x.actor,
        "action": x.action, "previous_status": x.previous_status, "new_status": x.new_status,
        "created_at": x.created_at.isoformat() if x.created_at else None} for x in rows],
        "meta": {"limit": limit, "offset": offset, "count": len(rows)}}
