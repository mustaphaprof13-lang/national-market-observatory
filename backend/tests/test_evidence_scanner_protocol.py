import struct

import pytest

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


def configure_scanner(monkeypatch, fake):
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")
    monkeypatch.setattr(
        "app.core.evidence_scanner.socket.create_connection",
        lambda *args, **kwargs: fake,
    )


def test_scanner_frames_large_file_in_64k_chunks(monkeypatch):
    fake = FakeClamAVConnection(b"stream: OK\\0")
    configure_scanner(monkeypatch, fake)
    content = b"x" * (64 * 1024 + 9)

    assert scan_evidence_file(content) is True
    payload = fake.sent[len(b"zINSTREAM\\0"):]
    first_size = struct.unpack("!I", payload[:4])[0]
    second_offset = 4 + first_size
    second_size = struct.unpack("!I", payload[second_offset:second_offset + 4])[0]
    end_offset = second_offset + 4 + second_size

    assert first_size == 64 * 1024
    assert second_size == 9
    assert struct.unpack("!I", payload[end_offset:end_offset + 4])[0] == 0


def test_scanner_rejects_unrecognized_clamav_response(monkeypatch):
    fake = FakeClamAVConnection(b"stream: ERROR\\0")
    configure_scanner(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="invalid scan result"):
        scan_evidence_file(b"sample")


@pytest.mark.parametrize(
    "response",
    [
        b"fake stream: OK\\0",
        b"stream: not-a-real-clean-result OK\\0",
        b"stream: : FOUND\\0",
    ],
)
def test_scanner_rejects_forged_or_malformed_success_response(monkeypatch, response):
    fake = FakeClamAVConnection(response)
    configure_scanner(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="invalid scan result"):
        scan_evidence_file(b"sample")


def test_scanner_rejects_oversized_response(monkeypatch):
    fake = FakeClamAVConnection(b"x" * 4097 + b"\\0")
    configure_scanner(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="maximum allowed size"):
        scan_evidence_file(b"sample")


def test_scanner_fails_closed_when_server_disconnects(monkeypatch):
    fake = FakeClamAVConnection(b"")
    configure_scanner(monkeypatch, fake)

    with pytest.raises(RuntimeError, match="without a result"):
        scan_evidence_file(b"sample")


def test_scanner_wraps_connection_errors(monkeypatch):
    monkeypatch.setattr(settings, "evidence_clamav_host", "clamav.internal")

    def fail_connection(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("app.core.evidence_scanner.socket.create_connection", fail_connection)

    with pytest.raises(RuntimeError, match="scan failed"):
        scan_evidence_file(b"sample")
