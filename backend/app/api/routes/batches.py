import hashlib
from datetime import date
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status, UploadFile, File, Form
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import require_admin
from app.api.routes.auth import get_current_user
from app.models.organization_user import OrganizationUser
from app.db.session import SessionLocal
from app.models.catalog import Batch, EvidenceRecord, Product, ProductVariant
from app.models.batch_audit import BatchAuditLog
from app.models.accreditation import LaboratoryAccreditation
from app.models.organization import Organization
from app.core import evidence_storage, evidence_scanner

router = APIRouter(prefix="/api/v1", tags=["Traceability"])


MAX_EVIDENCE_FILE_BYTES = 10 * 1024 * 1024
ALLOWED_EVIDENCE_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/webp"}


def validate_evidence_file(content_type: str | None, content: bytes) -> str:
    if not content:
        raise HTTPException(status_code=400, detail="الملف فارغ")
    if content_type not in ALLOWED_EVIDENCE_TYPES:
        raise HTTPException(status_code=415, detail="نوع الملف غير مسموح؛ الأنواع المقبولة PDF وJPG وPNG وWEBP")
    signatures = {
        "application/pdf": content.startswith(b"%PDF-"),
        "image/jpeg": content.startswith(b"\xff\xd8\xff"),
        "image/png": content.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": len(content) >= 12 and content.startswith(b"RIFF") and content[8:12] == b"WEBP",
    }
    if not signatures.get(content_type, False):
        raise HTTPException(status_code=415, detail="محتوى الملف لا يطابق نوعه المعلن")
    return content_type


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class BatchSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    variant_id: UUID
    batch_number: str = Field(min_length=1, max_length=150)
    production_date: date | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def validate_dates(self):
        if self.production_date and self.expiry_date and self.expiry_date < self.production_date:
            raise ValueError("تاريخ انتهاء الصلاحية لا يمكن أن يسبق تاريخ الإنتاج")
        return self


class BatchReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(registered|rejected)$")


class EvidenceSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    evidence_type: str = Field(
        pattern=r"^(lab_report|certificate|origin_certificate|inspection_report|other)$"
    )
    source_organization_id: UUID | None = None


class EvidenceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern=r"^(verified|rejected)$")


def _audit(db: Session, batch_id: UUID, action: str, previous: str, new: str, actor: str = "admin"):
    db.add(BatchAuditLog(
        batch_id=batch_id,
        actor=actor,
        action=action,
        previous_status=previous,
        new_status=new,
    ))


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

    public_evidence = []
    for item in evidence_records:
        record = {
            "type": item.evidence_type,
            # Verification may cover a metadata-only record; expose file presence
            # explicitly so consumers never imply an attachment was reviewed.
            "file_attached": bool(item.file_storage_key),
            "verified_at": item.created_at.isoformat() if item.created_at else None,
        }
        if item.source_organization_id:
            issuer = db.get(Organization, item.source_organization_id)
            if issuer is None or issuer.status != "approved":
                continue
            record["issuer"] = issuer.trade_name or issuer.legal_name
            # Only laboratory reports require a current laboratory accreditation.
            # Manufacturer-issued certificates and other evidence types must not
            # disappear merely because their issuer is not a laboratory.
            if item.evidence_type == "lab_report":
                accreditation = db.scalar(
                    select(LaboratoryAccreditation).where(
                        LaboratoryAccreditation.organization_id == item.source_organization_id,
                        LaboratoryAccreditation.status == "verified",
                        LaboratoryAccreditation.expiry_date >= date.today(),
                    ).order_by(LaboratoryAccreditation.expiry_date.desc())
                )
                if accreditation is None or issuer.organization_type != "laboratory":
                    continue
                record["accreditation_number"] = accreditation.accreditation_number
                record["accreditation_body"] = accreditation.accreditation_body
                record["accreditation_scope"] = accreditation.scope
        public_evidence.append(record)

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
            "verified_evidence": public_evidence,
        },
        "notice": "العثور على سجل إلكتروني لا يثبت وحده أصالة المنتج أو سلامته؛ يرجى قراءة حالة الدفعة والأدلة المعروضة.",
    }


def _published_batch_statement():
    return (
        select(Batch, ProductVariant, Product)
        .join(ProductVariant, Batch.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id)
        .outerjoin(Organization, Product.organization_id == Organization.id)
        .where(
            Product.status == "published",
            Batch.status == "registered",
            or_(Product.organization_id.is_(None), Organization.status == "approved"),
        )
    )


@router.post("/batches/me", status_code=status.HTTP_201_CREATED)
def submit_organization_batch(payload: BatchSubmission, user: OrganizationUser = Depends(get_current_user), db: Session = Depends(get_db)):
    variant = db.get(ProductVariant, payload.variant_id)
    if variant is None:
        raise HTTPException(status_code=404, detail="نسخة المنتج غير موجودة")
    product = db.get(Product, variant.product_id)
    if product is None or product.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="نسخة المنتج ليست ضمن مؤسستك")
    if product.status != "published":
        raise HTTPException(status_code=409, detail="لا يمكن تسجيل دفعة إلا لمنتج منشور")
    organization = db.get(Organization, user.organization_id)
    if organization is None or organization.status != "approved":
        raise HTTPException(status_code=403, detail="المؤسسة غير معتمدة أو موقوفة")
    batch = Batch(variant_id=variant.id, manufacturer_id=organization.id, batch_number=payload.batch_number,
                  production_date=payload.production_date, expiry_date=payload.expiry_date, status="pending")
    db.add(batch); db.flush()
    _audit(db, batch.id, "organization_batch_submission", "new", "pending", actor=str(user.id))
    db.commit(); db.refresh(batch)
    return {"success": True, "message": "تم تسجيل الدفعة وهي قيد المراجعة الإدارية",
            "data": {"id": str(batch.id), "variant_id": str(batch.variant_id), "batch_number": batch.batch_number,
                     "production_date": batch.production_date.isoformat() if batch.production_date else None,
                     "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None, "status": batch.status}}


@router.get("/batches/me")
def list_organization_batches(limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0),
                              user: OrganizationUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Batch, ProductVariant, Product).join(ProductVariant, Batch.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id).where(Product.organization_id == user.organization_id)
        .order_by(Batch.id.desc()).limit(limit).offset(offset)).all()
    return {"success": True, "data": [{"id": str(batch.id), "batch_number": batch.batch_number, "status": batch.status,
        "production_date": batch.production_date.isoformat() if batch.production_date else None,
        "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None, "product_id": str(product.id),
        "product_name": product.product_name, "variant_id": str(variant.id), "variant_name": variant.variant_name}
        for batch, variant, product in rows], "meta": {"limit": limit, "offset": offset, "count": len(rows)}}


@router.post("/batches/{batch_id}/evidence/me", status_code=status.HTTP_201_CREATED)
def submit_organization_batch_evidence(batch_id: UUID, payload: EvidenceSubmission,
                                       user: OrganizationUser = Depends(get_current_user), db: Session = Depends(get_db)):
    organization = db.get(Organization, user.organization_id); batch = db.get(Batch, batch_id)
    if organization is None or organization.status != "approved" or batch is None:
        raise HTTPException(status_code=404, detail="الدفعة أو المؤسسة غير موجودة")
    variant = db.get(ProductVariant, batch.variant_id); product = db.get(Product, variant.product_id) if variant else None
    is_manufacturer = product is not None and product.organization_id == organization.id
    if payload.evidence_type == "lab_report":
        if organization.organization_type != "laboratory":
            raise HTTPException(status_code=403, detail="تقارير التحليل لا يقدمها إلا حساب مخبر")
        active = db.scalar(select(LaboratoryAccreditation.id).where(LaboratoryAccreditation.organization_id == organization.id,
            LaboratoryAccreditation.status == "verified", LaboratoryAccreditation.expiry_date >= date.today()))
        if active is None: raise HTTPException(status_code=403, detail="المخبر لا يملك اعتمادًا ساريًا")
        if batch.status != "registered": raise HTTPException(status_code=409, detail="لا يمكن إرفاق تقرير مخبري قبل اعتماد الدفعة")
    else:
        if not is_manufacturer: raise HTTPException(status_code=403, detail="يمكن للمؤسسة إرفاق أدلة دفعات منتجاتها فقط")
        if batch.status not in {"pending", "registered"}: raise HTTPException(status_code=409, detail="الدفعة غير متاحة لإضافة دليل")
    evidence = EvidenceRecord(evidence_type=payload.evidence_type, subject_type="batch", subject_id=batch.id,
        source_organization_id=organization.id, verification_status="pending")
    db.add(evidence); db.flush()
    _audit(db, batch.id, "organization_evidence_submission", "none", "pending", actor=str(user.id))
    db.commit(); db.refresh(evidence)
    return {"success": True, "message": "تم تسجيل الدليل وهو بانتظار التحقق الإداري",
        "data": {"id": str(evidence.id), "batch_id": str(batch.id), "evidence_type": evidence.evidence_type,
                 "verification_status": evidence.verification_status}}


@router.post("/batches/{batch_id}/evidence/me/upload", status_code=status.HTTP_201_CREATED)
async def upload_organization_batch_evidence(
    batch_id: UUID,
    evidence_type: str = Form(..., pattern=r"^(lab_report|certificate|origin_certificate|inspection_report|other)$"),
    file: UploadFile = File(...),
    user: OrganizationUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    organization = db.get(Organization, user.organization_id)
    batch = db.get(Batch, batch_id)
    if organization is None or organization.status != "approved" or batch is None:
        raise HTTPException(status_code=404, detail="الدفعة أو المؤسسة غير موجودة")

    variant = db.get(ProductVariant, batch.variant_id)
    product = db.get(Product, variant.product_id) if variant else None
    is_manufacturer = product is not None and product.organization_id == organization.id

    if evidence_type == "lab_report":
        if organization.organization_type != "laboratory":
            raise HTTPException(status_code=403, detail="تقارير التحليل لا يقدمها إلا حساب مخبر")
        active = db.scalar(select(LaboratoryAccreditation.id).where(
            LaboratoryAccreditation.organization_id == organization.id,
            LaboratoryAccreditation.status == "verified",
            LaboratoryAccreditation.expiry_date >= date.today(),
        ))
        if active is None:
            raise HTTPException(status_code=403, detail="المخبر لا يملك اعتمادًا ساريًا")
        if batch.status != "registered":
            raise HTTPException(status_code=409, detail="لا يمكن إرفاق تقرير مخبري قبل اعتماد الدفعة")
    else:
        if not is_manufacturer:
            raise HTTPException(status_code=403, detail="يمكن للمؤسسة إرفاق أدلة دفعات منتجاتها فقط")
        if batch.status not in {"pending", "registered"}:
            raise HTTPException(status_code=409, detail="الدفعة غير متاحة لإضافة دليل")

    content = await file.read(MAX_EVIDENCE_FILE_BYTES + 1)
    if len(content) > MAX_EVIDENCE_FILE_BYTES:
        raise HTTPException(status_code=413, detail="الحد الأقصى لحجم الملف 10 ميغابايت")
    content_type = validate_evidence_file(file.content_type, content)
    try:
        clean = evidence_scanner.scan_evidence_file(content)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="خدمة فحص الملفات غير متاحة؛ لم يتم حفظ الملف")
    if not clean:
        raise HTTPException(status_code=422, detail="رفض نظام فحص البرمجيات الخبيثة هذا الملف")
    storage_key = f"evidence/{uuid4().hex}"
    try:
        evidence_storage.put_private_object(storage_key, content, content_type)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="خدمة التخزين الخاص غير متاحة حاليًا")

    evidence = EvidenceRecord(
        evidence_type=evidence_type,
        subject_type="batch",
        subject_id=batch.id,
        source_organization_id=organization.id,
        file_storage_key=storage_key,
        file_sha256=hashlib.sha256(content).hexdigest(),
        file_content_type=content_type,
        file_size_bytes=len(content),
        verification_status="pending",
    )
    try:
        db.add(evidence)
        db.flush()
        _audit(db, batch.id, "organization_evidence_file_upload", "none", "pending", actor=str(user.id))
        db.commit()
        db.refresh(evidence)
    except Exception:
        db.rollback()
        try:
            evidence_storage.delete_private_object(storage_key)
        except RuntimeError:
            pass
        raise
    return {
        "success": True,
        "message": "تم رفع الملف إلى التخزين الخاص وتسجيله؛ الدليل لا يزال بانتظار المراجعة الإدارية",
        "data": {
            "id": str(evidence.id),
            "batch_id": str(batch.id),
            "evidence_type": evidence.evidence_type,
            "verification_status": evidence.verification_status,
            "file_size_bytes": evidence.file_size_bytes,
            "file_sha256": evidence.file_sha256,
        },
    }


@router.post(
    "/batches/admin/submit",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def submit_batch(payload: BatchSubmission, db: Session = Depends(get_db)):
    variant = db.get(ProductVariant, payload.variant_id)
    if variant is None:
        raise HTTPException(status_code=404, detail="نسخة المنتج غير موجودة")

    product = db.get(Product, variant.product_id)
    if product is None or product.status != "published":
        raise HTTPException(status_code=400, detail="لا يمكن إنشاء دفعة لمنتج غير منشور")

    if product.organization_id is not None:
        from app.models.organization import Organization
        organization = db.get(Organization, product.organization_id)
        if organization is None or organization.status != "approved":
            raise HTTPException(status_code=400, detail="المؤسسة المرتبطة بالمنتج غير معتمدة")

    batch = Batch(
        variant_id=variant.id,
        manufacturer_id=product.organization_id,
        batch_number=payload.batch_number,
        production_date=payload.production_date,
        expiry_date=payload.expiry_date,
        status="pending",
    )
    db.add(batch)
    db.flush()
    _audit(db, batch.id, "batch_submission", "new", "pending")
    db.commit()
    db.refresh(batch)
    return {
        "success": True,
        "message": "تم تسجيل الدفعة وهي قيد المراجعة الإدارية",
        "data": {
            "id": str(batch.id),
            "variant_id": str(batch.variant_id),
            "batch_number": batch.batch_number,
            "production_date": batch.production_date.isoformat() if batch.production_date else None,
            "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None,
            "status": batch.status,
        },
    }


@router.get("/batches/admin/pending", dependencies=[Depends(require_admin)])
def list_pending_batches(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(Batch, ProductVariant, Product)
        .join(ProductVariant, Batch.variant_id == ProductVariant.id)
        .join(Product, ProductVariant.product_id == Product.id)
        .where(Batch.status == "pending")
        .order_by(Batch.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(batch.id),
                "batch_number": batch.batch_number,
                "status": batch.status,
                "production_date": batch.production_date.isoformat() if batch.production_date else None,
                "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None,
                "product_id": str(product.id),
                "product_name": product.product_name,
                "variant_id": str(variant.id),
                "variant_name": variant.variant_name,
            }
            for batch, variant, product in rows
        ],
        "meta": {"limit": limit, "offset": offset, "count": len(rows)},
    }


@router.patch("/batches/{batch_id}/review", dependencies=[Depends(require_admin)])
def review_batch(batch_id: UUID, payload: BatchReview, db: Session = Depends(get_db)):
    # Lock and recheck pending state to serialize concurrent decisions on this legacy review route.
    batch = db.scalar(select(Batch).where(Batch.id == batch_id, Batch.status == "pending").with_for_update())
    if batch is None:
        raise HTTPException(status_code=404, detail="طلب الدفعة غير موجود أو سبق البت فيه")

    if payload.status == "registered":
        variant = db.get(ProductVariant, batch.variant_id)
        product = db.get(Product, variant.product_id) if variant else None
        if product is None or product.status != "published":
            raise HTTPException(status_code=409, detail="لا يمكن اعتماد دفعة لمنتج غير منشور")
        if product.organization_id:
            organization = db.get(Organization, product.organization_id)
            if organization is None or organization.status != "approved":
                raise HTTPException(status_code=409, detail="المؤسسة المرتبطة بالمنتج غير معتمدة")
        duplicate = db.scalar(
            select(Batch.id)
            .where(
                func.lower(func.trim(Batch.batch_number)) == batch.batch_number.strip().lower(),
                Batch.status == "registered",
                Batch.id != batch.id,
            )
            .limit(1)
        )
        if duplicate:
            raise HTTPException(
                status_code=409,
                detail="رقم الدفعة مستخدم بالفعل في سجل منشور؛ لا يمكن اعتماد سجل ملتبس",
            )

    previous = batch.status
    batch.status = payload.status
    _audit(db, batch.id, "batch_review", previous, payload.status)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="رقم الدفعة مسجل مسبقًا؛ يجب أن يكون فريدًا بين الدفعات المعتمدة",
        )
    return {
        "success": True,
        "message": "تم تحديث حالة الدفعة",
        "data": {"id": str(batch.id), "batch_number": batch.batch_number, "status": batch.status},
    }

@router.post(
    "/batches/{batch_id}/evidence/admin/submit",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
def submit_batch_evidence(
    batch_id: UUID,
    payload: EvidenceSubmission,
    db: Session = Depends(get_db),
):
    batch = db.get(Batch, batch_id)
    if batch is None or batch.status not in {"pending", "registered"}:
        raise HTTPException(status_code=404, detail="الدفعة غير موجودة أو غير متاحة لإضافة دليل")
    if payload.evidence_type == "lab_report" and payload.source_organization_id is None:
        raise HTTPException(status_code=400, detail="يجب تحديد المخبر المصدر لتقرير التحليل")
    if payload.source_organization_id is not None:
        source = db.get(Organization, payload.source_organization_id)
        if source is None or source.status != "approved":
            raise HTTPException(status_code=400, detail="جهة إصدار الدليل غير موجودة أو غير معتمدة")
        if payload.evidence_type == "lab_report":
            if source.organization_type != "laboratory":
                raise HTTPException(status_code=400, detail="مصدر تقرير التحليل يجب أن يكون مخبرًا")
            active_accreditation = db.scalar(
                select(LaboratoryAccreditation.id).where(
                    LaboratoryAccreditation.organization_id == source.id,
                    LaboratoryAccreditation.status == "verified",
                    LaboratoryAccreditation.expiry_date >= date.today(),
                )
            )
            if active_accreditation is None:
                raise HTTPException(status_code=400, detail="المخبر لا يملك اعتمادًا ساريًا في المرصد")

    evidence = EvidenceRecord(
        evidence_type=payload.evidence_type,
        subject_type="batch",
        subject_id=batch.id,
        source_organization_id=payload.source_organization_id,
        verification_status="pending",
    )
    db.add(evidence)
    db.flush()
    _audit(db, batch.id, "evidence_submission", "none", "pending")
    db.commit()
    db.refresh(evidence)
    return {
        "success": True,
        "message": "تم تسجيل بيانات الدليل وهو بانتظار التحقق؛ لم يتم رفع ملف أو اعتماد محتواه",
        "data": {
            "id": str(evidence.id),
            "batch_id": str(batch.id),
            "evidence_type": evidence.evidence_type,
            "verification_status": evidence.verification_status,
        },
    }


@router.patch("/batches/evidence/{evidence_id}/review", dependencies=[Depends(require_admin)])
def review_batch_evidence(
    evidence_id: UUID,
    payload: EvidenceReview,
    db: Session = Depends(get_db),
):
    evidence = db.scalar(
        select(EvidenceRecord).where(
            EvidenceRecord.id == evidence_id,
            EvidenceRecord.subject_type == "batch",
            EvidenceRecord.verification_status == "pending",
        ).with_for_update()
    )
    if evidence is None:
        raise HTTPException(status_code=404, detail="الدليل غير موجود أو سبق البت فيه")
    batch = db.get(Batch, evidence.subject_id)
    if batch is None or batch.status != "registered":
        raise HTTPException(status_code=409, detail="يجب اعتماد الدفعة قبل مراجعة أدلتها")
    if payload.status == "verified":
        source = db.get(Organization, evidence.source_organization_id) if evidence.source_organization_id else None
        if evidence.source_organization_id and (source is None or source.status != "approved"):
            raise HTTPException(status_code=409, detail="جهة إصدار الدليل غير معتمدة")
        if evidence.evidence_type == "lab_report":
            if source is None or source.organization_type != "laboratory":
                raise HTTPException(status_code=409, detail="تقرير التحليل يجب أن يصدر عن مخبر معتمد")
            accreditation = db.scalar(
                select(LaboratoryAccreditation.id).where(
                    LaboratoryAccreditation.organization_id == source.id,
                    LaboratoryAccreditation.status == "verified",
                    LaboratoryAccreditation.expiry_date >= date.today(),
                )
            )
            if accreditation is None:
                raise HTTPException(status_code=409, detail="اعتماد المخبر غير ساري المفعول")
    evidence.verification_status = payload.status
    _audit(db, batch.id, "evidence_review", "pending", payload.status)
    db.commit()
    return {
        "success": True,
        "message": "تم تحديث حالة الدليل",
        "data": {
            "id": str(evidence.id),
            "batch_id": str(batch.id),
            "verification_status": evidence.verification_status,
        },
    }


@router.get("/batches/admin/audit", dependencies=[Depends(require_admin)])
def list_batch_audit(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    records = db.scalars(
        select(BatchAuditLog)
        .order_by(BatchAuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "success": True,
        "data": [
            {
                "id": str(item.id),
                "batch_id": str(item.batch_id),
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


@router.get("/batches/{batch_id}/verification")
def verify_batch(batch_id: UUID, db: Session = Depends(get_db)):
    record = db.execute(
        _published_batch_statement().where(Batch.id == batch_id)
    ).first()
    if record is None:
        raise HTTPException(status_code=404, detail="سجل الدفعة غير موجود أو المنتج/الدفعة غير منشورين")
    batch, variant, product = record
    return _verification_payload(batch, variant, product, db)


@router.get("/batches/verification")
def verify_batch_by_number(
    batch_number: str = Query(min_length=1, max_length=150),
    db: Session = Depends(get_db),
):
    normalized_number = batch_number.strip().lower()
    if not normalized_number:
        raise HTTPException(status_code=422, detail="رقم الدفعة مطلوب")
    records = db.execute(
        _published_batch_statement()
        .where(func.lower(func.trim(Batch.batch_number)) == normalized_number)
        .limit(2)
    ).all()
    if not records:
        raise HTTPException(status_code=404, detail="رقم الدفعة غير موجود أو المنتج/الدفعة غير منشورين")
    if len(records) > 1:
        raise HTTPException(
            status_code=409,
            detail="رقم الدفعة مرتبط بأكثر من سجل منشور؛ يرجى استخدام رمز التحقق الفريد",
        )
    batch, variant, product = records[0]
    return _verification_payload(batch, variant, product, db)
