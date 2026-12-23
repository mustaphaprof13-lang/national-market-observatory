import uuid
from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.session import SessionLocal
from app.models.accreditation import LaboratoryAccreditation
from app.models.organization import Organization


def test_database_rejects_invalid_accreditation_dates_and_status():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:10]
    organization = Organization(
        legal_name=f"مخبر اختبار القيود {suffix}",
        organization_type="laboratory",
        country_code="DZ",
        status="approved",
    )
    db.add(organization)
    db.flush()
    organization_id = organization.id
    db.commit()

    try:
        invalid_dates = LaboratoryAccreditation(
            organization_id=organization_id,
            accreditation_number=f"ACC-DATE-{suffix}",
            accreditation_body="هيئة اختبار",
            scope="اختبار قاعدة البيانات",
            issue_date=date(2026, 12, 24),
            expiry_date=date(2026, 12, 23),
            status="pending",
        )
        db.add(invalid_dates)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        invalid_status = LaboratoryAccreditation(
            organization_id=organization_id,
            accreditation_number=f"ACC-STATUS-{suffix}",
            accreditation_body="هيئة اختبار",
            scope="اختبار قاعدة البيانات",
            issue_date=date(2026, 12, 23),
            expiry_date=date(2027, 12, 23),
            status="approved",
        )
        db.add(invalid_status)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        db.close()
        cleanup = SessionLocal()
        cleanup.query(LaboratoryAccreditation).filter(
            LaboratoryAccreditation.accreditation_number.in_(
                [f"ACC-DATE-{suffix}", f"ACC-STATUS-{suffix}"]
            )
        ).delete(synchronize_session=False)
        cleanup.query(Organization).filter(Organization.id == organization_id).delete(
            synchronize_session=False
        )
        cleanup.commit()
        cleanup.close()
