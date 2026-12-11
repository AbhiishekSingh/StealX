"""File storage for legal documents.

Development stores files under ./storage. Production uses a private S3 bucket with SSE-KMS
and short-lived signed URLs (same interface). Every stored file gets a SHA-256 fingerprint.
"""
import hashlib
import os
import uuid
from pathlib import Path

ALLOWED = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}
MAX_BYTES = 10 * 1024 * 1024
ROOT = Path(os.environ.get("STEELX_STORAGE_DIR", Path(__file__).resolve().parent.parent / "storage"))


def sniff(data: bytes) -> str | None:
    """Trust the bytes, not the file name or the browser's claim."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


def put(data: bytes) -> tuple[str, str, str]:
    """Store bytes. Returns (key, mime, sha256). Raises ValueError for bad files."""
    if len(data) > MAX_BYTES:
        raise ValueError("Files must be 10 MB or smaller.")
    mime = sniff(data)
    if mime not in ALLOWED:
        raise ValueError("Upload a PDF, PNG or JPG file.")
    digest = hashlib.sha256(data).hexdigest()
    key = f"docs/{digest[:2]}/{uuid.uuid4().hex}{ALLOWED[mime]}"
    path = ROOT / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return key, mime, digest


def get(key: str) -> bytes:
    path = (ROOT / key).resolve()
    if ROOT.resolve() not in path.parents:
        raise ValueError("Bad file key")
    return path.read_bytes()
