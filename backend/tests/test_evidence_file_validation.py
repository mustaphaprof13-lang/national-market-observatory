import pytest
from fastapi import HTTPException

from app.api.routes.batches import validate_evidence_file


@pytest.mark.parametrize(
    ("content_type", "payload"),
    [
        ("application/pdf", b"%PDF-1.7\nbody"),
        ("image/png", b"\x89PNG\r\n\x1a\n" + b"0" * 16),
        ("image/jpeg", b"\xff\xd8\xff" + b"0" * 16),
        ("image/webp", b"RIFF" + b"0" * 4 + b"WEBP" + b"0" * 8),
    ],
)
def test_evidence_file_accepts_supported_magic_bytes(content_type, payload):
    assert validate_evidence_file(content_type, payload) == content_type


def test_evidence_file_rejects_mime_spoofing():
    with pytest.raises(HTTPException) as error:
        validate_evidence_file("application/pdf", b"<html>not a pdf</html>")
    assert error.value.status_code == 415


def test_evidence_file_rejects_unsupported_types():
    with pytest.raises(HTTPException) as error:
        validate_evidence_file("text/plain", b"hello")
    assert error.value.status_code == 415


def test_evidence_file_rejects_empty_payload():
    with pytest.raises(HTTPException) as error:
        validate_evidence_file("application/pdf", b"")
    assert error.value.status_code == 400
