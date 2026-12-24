import socket
import struct

from app.core.config import settings


_MAX_SCANNER_RESPONSE_BYTES = 4096


def scan_evidence_file(content: bytes) -> bool:
    """Return True only when ClamAV reports a clean file; fail closed on scanner errors."""
    if not settings.evidence_clamav_host:
        raise RuntimeError("Evidence malware scanner is not configured")
    try:
        with socket.create_connection(
            (settings.evidence_clamav_host, settings.evidence_clamav_port),
            timeout=15,
        ) as connection:
            connection.settimeout(30)
            connection.sendall(b"zINSTREAM\0")
            for offset in range(0, len(content), 64 * 1024):
                chunk = content[offset:offset + 64 * 1024]
                connection.sendall(struct.pack("!I", len(chunk)) + chunk)
            connection.sendall(struct.pack("!I", 0))
            response = bytearray()
            while not response.endswith(b"\0"):
                part = connection.recv(4096)
                if not part:
                    raise RuntimeError("ClamAV closed the connection without a result")
                if len(response) + len(part) > _MAX_SCANNER_RESPONSE_BYTES:
                    raise RuntimeError("ClamAV response exceeded the maximum allowed size")
                response.extend(part)
        result = response.decode("utf-8", errors="replace").removesuffix("\0")
    except (OSError, TimeoutError, struct.error) as exc:
        raise RuntimeError("Evidence malware scan failed") from exc

    if result == "stream: OK":
        return True
    if result.startswith("stream: ") and result.endswith(" FOUND"):
        signature = result[len("stream: "):-len(" FOUND")]
        if signature.strip() and any(char.isalnum() for char in signature):
            return False
    raise RuntimeError("ClamAV returned an invalid scan result")
