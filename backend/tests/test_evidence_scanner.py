from app.core.config import settings
from app.core.evidence_scanner import scan_evidence_file


class FakeClamAVConnection:
    def __init__(self, response):
        self.response = response
        self.sent = bytearray()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def settimeout(self, _timeout):
        pass

    def sendall(self, data):
        self.sent.extend(data)

    def recv(self, _size):
        response, self.response = self.response, b""
        return response


def test_clamav_scanner_accepts_clean_response(monkeypatch):
    fake = FakeClamAVConnection(b"stream: OK\\0")
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")
    monkeypatch.setattr("app.core.evidence_scanner.socket.create_connection", lambda *args, **kwargs: fake)

    assert scan_evidence_file(b"%PDF-1.7") is True
    assert b"zINSTREAM\\0" in fake.sent


def test_clamav_scanner_rejects_infected_response(monkeypatch):
    fake = FakeClamAVConnection(b"stream: Eicar-Test-Signature FOUND\\0")
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")
    monkeypatch.setattr("app.core.evidence_scanner.socket.create_connection", lambda *args, **kwargs: fake)

    assert scan_evidence_file(b"infected sample") is False


def test_clamav_scanner_fails_closed_when_unconfigured(monkeypatch):
    monkeypatch.setattr(settings, "evidence_clamav_host", None)

    import pytest
    with pytest.raises(RuntimeError, match="not configured"):
        scan_evidence_file(b"%PDF-1.7")
