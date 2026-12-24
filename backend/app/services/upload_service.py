"""
Upload validation, atomic storage path safety, cross-issue reference authorization,
and strictly read-only orphan/missing-file storage auditing.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
from typing import Callable, Optional
import uuid
from fastapi import HTTPException
from sqlalchemy import inspect, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.interactions import ProofPhoto, UploadRecord
from ..models.issue import Issue
from ..models.user import User
from .scoping_service import apply_scoping_filter

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10 MB maximum upload limit
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
SAFE_UPLOAD_FILENAME_RE = re.compile(r"^[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
UPLOAD_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
ALLOWED_CONTENT_TYPES_BY_EXT = {
    ".jpg": {"image/jpeg", "image/jpg", "application/octet-stream"},
    ".jpeg": {"image/jpeg", "image/jpg", "application/octet-stream"},
    ".png": {"image/png", "application/octet-stream"},
    ".webp": {"image/webp", "application/octet-stream"},
}
ALLOWED_UPLOAD_ROLES = {"STUDENT", "TEACHER", "HOD", "TECHNICIAN", "SUPERVISOR", "ADMIN"}


@dataclass(frozen=True)
class UploadReferenceRecord:
    source_table: str
    record_id: int
    issue_id: int
    field_name: str
    url: str
    filename: Optional[str]


@dataclass(frozen=True)
class UnreferencedUploadFile:
    filename: str
    size_bytes: int
    modified_at_utc: str
    sha256_checksum: Optional[str] = None


@dataclass(frozen=True)
class TrackedUploadAuditEntry:
    upload_uuid: str
    stored_filename: str
    uploaded_by_user_id: int
    issue_id: Optional[int]
    purpose: str
    status: str
    file_size: int
    sha256_checksum: str
    disk_exists: bool
    disk_size_bytes: Optional[int] = None
    disk_sha256_checksum: Optional[str] = None
    checksum_matches: Optional[bool] = None


@dataclass(frozen=True)
class DuplicateUploadReference:
    identifier: str
    reference_count: int
    sources: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SuspiciousUploadEntry:
    location: str  # "database" or "filesystem"
    identifier: str
    reason: str


@dataclass(frozen=True)
class UploadStorageAuditReport:
    """Strictly read-only inventory reconciling DB upload references and metadata with disk storage."""

    upload_dir_exists: bool
    referenced_existing: list[UploadReferenceRecord] = field(default_factory=list)
    missing_referenced_files: list[UploadReferenceRecord] = field(default_factory=list)
    unreferenced_files: list[UnreferencedUploadFile] = field(default_factory=list)
    suspicious_entries: list[SuspiciousUploadEntry] = field(default_factory=list)
    total_disk_files: int = 0
    tracked_files: list[TrackedUploadAuditEntry] = field(default_factory=list)
    untracked_files: list[UnreferencedUploadFile] = field(default_factory=list)
    missing_metadata_files: list[TrackedUploadAuditEntry] = field(default_factory=list)
    duplicate_references: list[DuplicateUploadReference] = field(default_factory=list)

    @property
    def referenced_existing_count(self) -> int:
        return len(self.referenced_existing)

    @property
    def missing_referenced_count(self) -> int:
        return len(self.missing_referenced_files)

    @property
    def unreferenced_count(self) -> int:
        return len(self.unreferenced_files)

    @property
    def suspicious_count(self) -> int:
        return len(self.suspicious_entries)

    @property
    def total_db_references(self) -> int:
        return len(self.referenced_existing) + len(self.missing_referenced_files)

    @property
    def tracked_count(self) -> int:
        return len(self.tracked_files)

    @property
    def untracked_count(self) -> int:
        return len(self.untracked_files)

    @property
    def missing_metadata_count(self) -> int:
        return len(self.missing_metadata_files)

    @property
    def duplicate_references_count(self) -> int:
        return len(self.duplicate_references)


def validate_image_signature(content: bytes, ext: str) -> bool:
    """Validate file content begins with an authentic image signature (magic bytes)."""
    if len(content) < 12:
        return False
    if ext in (".jpg", ".jpeg"):
        return content.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return content.startswith(b"RIFF") and content[8:12] == b"WEBP"
    return False


def validate_upload_content_type(content_type: Optional[str], ext: str) -> bool:
    """Ensure provided MIME type (if any) matches the validated image extension."""
    if not content_type or not content_type.strip():
        return True
    normalized = content_type.split(";", 1)[0].strip().lower()
    allowed = ALLOWED_CONTENT_TYPES_BY_EXT.get(ext, set())
    return normalized in allowed


def resolve_safe_upload_path(filename: str, upload_dir: Path) -> Path:
    """Validate upload filename strictly and verify target remains inside upload_dir without symlinks."""
    if not filename or not SAFE_UPLOAD_FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid upload filename")

    upload_root = upload_dir.resolve()
    candidate = upload_root / filename
    if candidate.is_symlink():
        raise HTTPException(status_code=400, detail="Invalid file path")

    target_path = candidate.resolve()
    if not target_path.is_relative_to(upload_root) or target_path.parent != upload_root:
        raise HTTPException(status_code=400, detail="Invalid file path")
    return target_path


def save_validated_upload(
    contents: bytes,
    ext: str,
    upload_dir: Path,
    *,
    filename_factory: Callable[[], str] = lambda: uuid.uuid4().hex,
    max_attempts: int = 5,
) -> tuple[str, Path]:
    """
    Persist validated image bytes using a server-generated filename and exclusive create ('xb')
    so existing uploads can never be overwritten even on filename collision.
    """
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type '{ext}'. Only image files (.jpg, .jpeg, .png, .webp) allowed.",
        )

    upload_root = upload_dir.resolve()
    upload_root.mkdir(parents=True, exist_ok=True)

    for _ in range(max_attempts):
        unique_filename = f"{filename_factory()}{ext}"
        target_path = resolve_safe_upload_path(unique_filename, upload_root)
        try:
            with open(target_path, "xb") as buffer:
                buffer.write(contents)
            return unique_filename, target_path
        except FileExistsError:
            continue

    raise HTTPException(
        status_code=409,
        detail="Could not allocate a unique upload filename without collision; please retry",
    )


def sanitize_original_filename(raw_filename: Optional[str]) -> str:
    """Strip paths/control characters from client-supplied filenames and bound length."""
    if not raw_filename or not isinstance(raw_filename, str):
        return "upload"
    cleaned = raw_filename.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in cleaned if 32 <= ord(ch) < 127)
    cleaned = cleaned.strip().lstrip(".")
    if not cleaned:
        return "upload"
    return cleaned[:255]


def compute_sha256_hex(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def _compute_file_sha256(path: Path) -> Optional[str]:
    """Read-only SHA-256 digest of a regular file without following symlinks."""
    if path.is_symlink() or not path.is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def safe_cleanup_newly_created_upload(target_path: Optional[Path], upload_dir: Path) -> bool:
    """
    Delete ONLY a newly created regular file inside upload_dir after a DB persistence failure.
    Never follows symlinks and never touches files outside upload_dir.
    """
    if target_path is None:
        return False
    try:
        upload_root = upload_dir.resolve()
        if target_path.is_symlink():
            return False
        resolved = target_path.resolve()
        if not resolved.is_relative_to(upload_root) or resolved.parent != upload_root:
            return False
        if not resolved.is_file():
            return False
        resolved.unlink()
        return True
    except OSError:
        return False


def persist_upload_with_metadata(
    db: Session,
    *,
    contents: bytes,
    original_filename: Optional[str],
    content_type: Optional[str],
    ext: str,
    upload_dir: Path,
    uploaded_by_user_id: int,
    purpose: str = "UNLINKED",
    filename_factory: Callable[[], str] = lambda: uuid.uuid4().hex,
    max_attempts: int = 5,
    after_db_insert: Optional[Callable[[Session, UploadRecord], None]] = None,
) -> UploadRecord:
    """
    Persist validated image bytes to disk atomically and record UploadRecord metadata.
    If database persistence fails, rolls back the DB transaction and cleans up ONLY
    the newly written file from this call.
    """
    unique_filename, target_path = save_validated_upload(
        contents,
        ext,
        upload_dir,
        filename_factory=filename_factory,
        max_attempts=max_attempts,
    )
    effective_mime = (
        content_type.split(";", 1)[0].strip().lower()
        if content_type and content_type.strip()
        else UPLOAD_MEDIA_TYPES.get(ext, "application/octet-stream")
    )
    if effective_mime == "application/octet-stream":
        effective_mime = UPLOAD_MEDIA_TYPES.get(ext, "application/octet-stream")

    record = UploadRecord(
        upload_uuid=str(uuid.UUID(bytes=os.urandom(16), version=4)),
        stored_filename=unique_filename,
        original_filename=sanitize_original_filename(original_filename),
        mime_type=effective_mime[:100],
        file_size=len(contents),
        sha256_checksum=compute_sha256_hex(contents),
        uploaded_by_user_id=uploaded_by_user_id,
        issue_id=None,
        purpose=purpose,
        status="PENDING",
    )
    try:
        db.add(record)
        db.flush()
        if after_db_insert is not None:
            after_db_insert(db, record)
        db.commit()
        db.refresh(record)
        return record
    except IntegrityError:
        db.rollback()
        safe_cleanup_newly_created_upload(target_path, upload_dir)
        raise HTTPException(
            status_code=409,
            detail="Duplicate upload metadata conflict; please retry upload.",
        )
    except HTTPException:
        db.rollback()
        safe_cleanup_newly_created_upload(target_path, upload_dir)
        raise
    except Exception:
        db.rollback()
        safe_cleanup_newly_created_upload(target_path, upload_dir)
        raise HTTPException(
            status_code=500,
            detail="Failed to persist upload metadata cleanly.",
        )


def link_upload_record_to_issue(
    db: Session,
    url: Optional[str],
    *,
    issue_id: int,
    purpose: str,
) -> Optional[UploadRecord]:
    """
    Associate an existing UploadRecord (if present) with its target issue in the active
    transaction. Legacy/synthetic URLs without an UploadRecord remain compatible.
    """
    if not url:
        return None
    filename, bad_reason = _extract_upload_filename(url)
    if bad_reason or not filename:
        return None
    record = db.query(UploadRecord).filter(UploadRecord.stored_filename == filename).first()
    if not record:
        return None
    if record.issue_id is None:
        record.issue_id = issue_id
        record.purpose = purpose
        record.status = "LINKED"
    return record


def ensure_upload_reference_allowed(
    db: Session,
    url: Optional[str],
    current_user: User,
    *,
    target_issue_id: Optional[int] = None,
) -> None:
    """
    Prevent cross-scope and cross-owner upload link hijacking:
    1. A user cannot attach another user's pending (unlinked) UploadRecord unless ADMIN/SUPERVISOR.
    2. A user cannot attach an existing /uploads/... URL linked to another issue outside their scope.
    """
    if not url:
        return
    canonical = url.strip()
    if not canonical.startswith("/uploads/"):
        return

    filename, bad_reason = _extract_upload_filename(canonical)
    upload_rec = None
    if not bad_reason and filename:
        upload_rec = (
            db.query(UploadRecord)
            .filter(UploadRecord.stored_filename == filename)
            .first()
        )
        if upload_rec and upload_rec.issue_id is None:
            role = (getattr(current_user, "role", None) or "").strip().upper()
            if upload_rec.uploaded_by_user_id != current_user.id and role not in {"ADMIN", "SUPERVISOR"}:
                raise HTTPException(
                    status_code=403,
                    detail="Not authorised: pending upload belongs to another user.",
                )

    direct_ids = {
        row[0]
        for row in db.query(Issue.id)
        .filter(or_(Issue.image_url == canonical, Issue.resolution_proof_url == canonical))
        .all()
    }
    proof_ids = {
        row[0]
        for row in db.query(ProofPhoto.issue_id)
        .filter(ProofPhoto.photo_url == canonical)
        .all()
    }
    metadata_ids = (
        {upload_rec.issue_id}
        if upload_rec is not None and upload_rec.issue_id is not None
        else set()
    )
    other_issue_ids = (direct_ids | proof_ids | metadata_ids) - (
        {target_issue_id} if target_issue_id is not None else set()
    )
    if not other_issue_ids:
        return

    scoped_query = db.query(Issue.id).filter(Issue.id.in_(other_issue_ids))
    if current_user.role == "STUDENT":
        scoped_query = scoped_query.filter(
            Issue.scope != "FACULTY_ROOM",
            Issue.is_faculty_private == False,
        )
    accessible_ids = {
        row[0]
        for row in apply_scoping_filter(scoped_query, current_user, scope_view="ALL").all()
    }
    if accessible_ids != other_issue_ids:
        raise HTTPException(
            status_code=403,
            detail="Not authorised: referenced upload belongs to an issue outside your permitted scope.",
        )


def _extract_upload_filename(url: str) -> tuple[Optional[str], Optional[str]]:
    """Return (filename, suspicious_reason) for a database upload URL."""
    if not isinstance(url, str) or not url.strip():
        return None, "Blank upload URL"
    trimmed = url.strip()
    if not trimmed.startswith("/uploads/"):
        return None, f"Unexpected non-/uploads/ reference: {trimmed}"
    remainder = trimmed[len("/uploads/"):]
    if not SAFE_UPLOAD_FILENAME_RE.match(remainder):
        return None, f"Invalid or unsafe upload path: {trimmed}"
    return remainder, None


def _extract_candidate_basename_from_unsupported_url(url: str) -> Optional[str]:
    """Extract final path segment from an unsupported URL so referenced disk files are not misclassified as orphans."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip().split("?", 1)[0].split("#", 1)[0].replace("\\", "/")
    if not cleaned:
        return None
    segment = cleaned.rsplit("/", 1)[-1].strip()
    return segment or None


def audit_upload_storage(
    db: Session,
    upload_dir: Path,
) -> UploadStorageAuditReport:
    """
    Perform a strictly read-only audit comparing database upload URLs and UploadRecord
    metadata against files in upload_dir. Never modifies DB rows, deletes files, or
    follows symlinks outside upload_dir.
    """
    valid_disk_files: dict[str, UnreferencedUploadFile] = {}
    suspicious: list[SuspiciousUploadEntry] = []
    total_disk_files = 0

    if upload_dir.is_symlink():
        dir_exists = False
        suspicious.append(
            SuspiciousUploadEntry(
                location="filesystem",
                identifier=upload_dir.name or str(upload_dir),
                reason="Upload root directory itself is a symlink",
            )
        )
    elif upload_dir.exists() and not upload_dir.is_dir():
        dir_exists = False
        suspicious.append(
            SuspiciousUploadEntry(
                location="filesystem",
                identifier=upload_dir.name or str(upload_dir),
                reason="Upload root path exists but is not a directory",
            )
        )
    else:
        dir_exists = upload_dir.is_dir()

    if dir_exists:
        with os.scandir(upload_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if entry.is_symlink():
                suspicious.append(
                    SuspiciousUploadEntry(
                        location="filesystem",
                        identifier=entry.name,
                        reason="Symlink found inside upload storage",
                    )
                )
                continue
            if entry.is_dir(follow_symlinks=False):
                suspicious.append(
                    SuspiciousUploadEntry(
                        location="filesystem",
                        identifier=entry.name,
                        reason="Unexpected directory inside upload storage",
                    )
                )
                continue
            if not entry.is_file(follow_symlinks=False):
                suspicious.append(
                    SuspiciousUploadEntry(
                        location="filesystem",
                        identifier=entry.name,
                        reason="Non-regular filesystem entry inside upload storage",
                    )
                )
                continue

            total_disk_files += 1
            if not SAFE_UPLOAD_FILENAME_RE.match(entry.name):
                suspicious.append(
                    SuspiciousUploadEntry(
                        location="filesystem",
                        identifier=entry.name,
                        reason="Filename does not match allowed upload naming policy",
                    )
                )
                continue

            st = entry.stat(follow_symlinks=False)
            mtime_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
            digest = _compute_file_sha256(Path(entry.path))
            valid_disk_files[entry.name] = UnreferencedUploadFile(
                filename=entry.name,
                size_bytes=st.st_size,
                modified_at_utc=mtime_iso,
                sha256_checksum=digest,
            )

    # Gather all DB references across Issue and ProofPhoto
    raw_refs: list[tuple[str, int, int, str, str]] = []
    for iid, img_url, res_url in db.query(
        Issue.id, Issue.image_url, Issue.resolution_proof_url
    ).filter(
        or_(Issue.image_url.is_not(None), Issue.resolution_proof_url.is_not(None))
    ).order_by(Issue.id.asc()).all():
        if img_url is not None:
            raw_refs.append(("issues", iid, iid, "image_url", img_url))
        if res_url is not None:
            raw_refs.append(("issues", iid, iid, "resolution_proof_url", res_url))

    for pid, iid, photo_url in db.query(
        ProofPhoto.id, ProofPhoto.issue_id, ProofPhoto.photo_url
    ).order_by(ProofPhoto.id.asc()).all():
        raw_refs.append(("proof_photos", pid, iid, "photo_url", photo_url))

    referenced_existing: list[UploadReferenceRecord] = []
    missing_referenced: list[UploadReferenceRecord] = []
    referenced_filenames: set[str] = set()
    unsupported_referenced_filenames: set[str] = set()
    refs_by_filename: dict[str, list[tuple[str, int]]] = {}

    for source_table, record_id, issue_id, field_name, url in raw_refs:
        filename, bad_reason = _extract_upload_filename(url)
        if bad_reason:
            suspicious.append(
                SuspiciousUploadEntry(
                    location="database",
                    identifier=f"{source_table}#{record_id}.{field_name}",
                    reason=bad_reason,
                )
            )
            candidate = _extract_candidate_basename_from_unsupported_url(url)
            if candidate and candidate in valid_disk_files:
                unsupported_referenced_filenames.add(candidate)
            continue

        assert filename is not None
        referenced_filenames.add(filename)
        refs_by_filename.setdefault(filename, []).append(
            (f"{source_table}#{record_id}.{field_name}", issue_id)
        )
        ref = UploadReferenceRecord(
            source_table=source_table,
            record_id=record_id,
            issue_id=issue_id,
            field_name=field_name,
            url=url,
            filename=filename,
        )
        if filename in valid_disk_files:
            referenced_existing.append(ref)
        else:
            missing_referenced.append(ref)

    duplicate_references: list[DuplicateUploadReference] = []
    for fname, source_pairs in sorted(refs_by_filename.items()):
        distinct_issues = {iid for _src, iid in source_pairs}
        proof_sources = [src for src, _iid in source_pairs if src.startswith("proof_photos#")]
        issue_sources = [src for src, _iid in source_pairs if src.startswith("issues#")]
        # Legitimate single-issue resolution writes one issues.resolution_proof_url + one proof_photos row.
        # Flag when referenced by multiple issues, multiple proof_photos rows, or both issue fields.
        if len(distinct_issues) > 1 or len(proof_sources) > 1 or len(issue_sources) > 1:
            duplicate_references.append(
                DuplicateUploadReference(
                    identifier=fname,
                    reference_count=len(source_pairs),
                    sources=[src for src, _iid in source_pairs],
                )
            )

    # Audit UploadRecord metadata if table exists (supports pre-0004 DBs read-only)
    tracked_files: list[TrackedUploadAuditEntry] = []
    missing_metadata_files: list[TrackedUploadAuditEntry] = []
    tracked_filenames: set[str] = set()
    metadata_rows: list[UploadRecord] = []
    if inspect(db.get_bind()).has_table("upload_records"):
        metadata_rows = db.query(UploadRecord).order_by(UploadRecord.id.asc()).all()

    metadata_by_filename: dict[str, list[UploadRecord]] = {}
    for rec in metadata_rows:
        if not rec.stored_filename or not SAFE_UPLOAD_FILENAME_RE.match(rec.stored_filename):
            suspicious.append(
                SuspiciousUploadEntry(
                    location="database",
                    identifier=f"upload_records#{rec.id}.stored_filename",
                    reason=f"Invalid stored_filename in upload_records: {rec.stored_filename}",
                )
            )
            continue

        metadata_by_filename.setdefault(rec.stored_filename, []).append(rec)
        tracked_filenames.add(rec.stored_filename)
        disk_meta = valid_disk_files.get(rec.stored_filename)
        if disk_meta is not None:
            checksum_matches = (
                disk_meta.sha256_checksum == rec.sha256_checksum
                if disk_meta.sha256_checksum is not None
                else None
            )
            if checksum_matches is False or disk_meta.size_bytes != rec.file_size:
                suspicious.append(
                    SuspiciousUploadEntry(
                        location="database",
                        identifier=f"upload_records#{rec.id}",
                        reason="Metadata size/checksum mismatch against disk file",
                    )
                )
            tracked_files.append(
                TrackedUploadAuditEntry(
                    upload_uuid=rec.upload_uuid,
                    stored_filename=rec.stored_filename,
                    uploaded_by_user_id=rec.uploaded_by_user_id,
                    issue_id=rec.issue_id,
                    purpose=rec.purpose,
                    status=rec.status,
                    file_size=rec.file_size,
                    sha256_checksum=rec.sha256_checksum,
                    disk_exists=True,
                    disk_size_bytes=disk_meta.size_bytes,
                    disk_sha256_checksum=disk_meta.sha256_checksum,
                    checksum_matches=checksum_matches,
                )
            )
        else:
            missing_metadata_files.append(
                TrackedUploadAuditEntry(
                    upload_uuid=rec.upload_uuid,
                    stored_filename=rec.stored_filename,
                    uploaded_by_user_id=rec.uploaded_by_user_id,
                    issue_id=rec.issue_id,
                    purpose=rec.purpose,
                    status=rec.status,
                    file_size=rec.file_size,
                    sha256_checksum=rec.sha256_checksum,
                    disk_exists=False,
                )
            )

    for fname, recs in sorted(metadata_by_filename.items()):
        if len(recs) > 1:
            duplicate_references.append(
                DuplicateUploadReference(
                    identifier=f"upload_records:{fname}",
                    reference_count=len(recs),
                    sources=[f"upload_records#{r.id}" for r in recs],
                )
            )

    untracked_files = [
        meta
        for fname, meta in sorted(valid_disk_files.items())
        if fname not in tracked_filenames
    ]

    unreferenced_files = [
        meta
        for fname, meta in sorted(valid_disk_files.items())
        if fname not in referenced_filenames and fname not in unsupported_referenced_filenames
    ]

    return UploadStorageAuditReport(
        upload_dir_exists=dir_exists,
        referenced_existing=referenced_existing,
        missing_referenced_files=missing_referenced,
        unreferenced_files=unreferenced_files,
        suspicious_entries=suspicious,
        total_disk_files=total_disk_files,
        tracked_files=tracked_files,
        untracked_files=untracked_files,
        missing_metadata_files=missing_metadata_files,
        duplicate_references=duplicate_references,
    )
