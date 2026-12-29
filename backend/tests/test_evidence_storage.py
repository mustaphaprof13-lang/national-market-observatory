from app.core import evidence_storage
from app.core.config import settings


def test_evidence_upload_explicitly_requests_server_side_encryption(monkeypatch):
    class FakeS3:
        def __init__(self):
            self.upload = None

        def put_object(self, **kwargs):
            self.upload = kwargs

    client = FakeS3()
    monkeypatch.setattr(settings, "evidence_s3_bucket", "private-evidence")
    monkeypatch.setattr(evidence_storage, "get_s3_client", lambda: client)

    evidence_storage.put_private_object("evidence/random-key", b"private evidence", "application/pdf")

    assert client.upload == {
        "Bucket": "private-evidence",
        "Key": "evidence/random-key",
        "Body": b"private evidence",
        "ContentType": "application/pdf",
        "ServerSideEncryption": "AES256",
    }
