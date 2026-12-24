from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import relationship
from ..database import Base

class ProofPhoto(Base):
    __tablename__ = "proof_photos"

    id = Column(Integer, primary_key=True, index=True)
    issue_id = Column(Integer, ForeignKey("issues.id"), nullable=False)
    photo_url = Column(String(255), nullable=False)
    photo_type = Column(String(30), default="AFTER_FIX")  # BEFORE_WORK, AFTER_FIX
    uploaded_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    uploaded_at = Column(DateTime, default=datetime.utcnow)

    issue = relationship("Issue", back_populates="proof_photos")
    uploader = relationship("User")

class Comment(Base):
    __tablename__ = "comments"

    id = Column(Integer, primary_key=True, index=True)
    issue_id = Column(Integer, ForeignKey("issues.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    message = Column(Text, nullable=False)
    is_staff_only_note = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    issue = relationship("Issue", back_populates="comments")
    user = relationship("User", back_populates="comments")

class Upvote(Base):
    __tablename__ = "upvotes"
    __table_args__ = (
        UniqueConstraint("issue_id", "user_id", name="uq_upvote_issue_user"),
    )

    id = Column(Integer, primary_key=True, index=True)
    issue_id = Column(Integer, ForeignKey("issues.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    issue = relationship("Issue", back_populates="upvotes")
    user = relationship("User", back_populates="upvotes")

class BroadcastNotice(Base):
    __tablename__ = "broadcast_notices"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(150), nullable=False)
    message = Column(Text, nullable=False)
    scope = Column(String(50), default="CAMPUS_WIDE")  # CAMPUS_WIDE or department code
    is_active = Column(Boolean, default=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    author = relationship("User")


class RevokedToken(Base):
    """Persistent store of invalidated JWT session identifiers (jti) until expiration."""

    __tablename__ = "revoked_tokens"

    id = Column(Integer, primary_key=True, index=True)
    jti = Column(String(64), unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    revoked_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class UploadRecord(Base):
    """Ownership, checksum, and issue-association metadata for uploaded files."""

    __tablename__ = "upload_records"

    id = Column(Integer, primary_key=True, index=True)
    upload_uuid = Column(String(36), unique=True, index=True, nullable=False)
    stored_filename = Column(String(255), unique=True, index=True, nullable=False)
    original_filename = Column(String(255), nullable=False)
    mime_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False)
    sha256_checksum = Column(String(64), index=True, nullable=False)
    uploaded_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    issue_id = Column(Integer, ForeignKey("issues.id"), nullable=True, index=True)
    purpose = Column(String(40), nullable=False, default="UNLINKED")
    status = Column(String(30), nullable=False, default="PENDING")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    uploader = relationship("User")
    issue = relationship("Issue")


class Notification(Base):
    """Persistent, deduplicated user notification record and durable read receipt."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("recipient_user_id", "notification_key", name="uq_notification_recipient_key"),
        Index("ix_notifications_recipient_created", "recipient_user_id", "created_at"),
        Index("ix_notifications_recipient_unread", "recipient_user_id", "is_read"),
    )

    id = Column(Integer, primary_key=True, index=True)
    notification_key = Column(String(120), nullable=False, index=True)
    recipient_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    category = Column(String(40), nullable=False)
    title = Column(String(160), nullable=False)
    message = Column(String(300), nullable=False)
    severity = Column(String(20), nullable=False, default="info")
    issue_id = Column(Integer, ForeignKey("issues.id", ondelete="CASCADE"), nullable=True, index=True)
    actor_name = Column(String(120), nullable=True)
    actor_role = Column(String(30), nullable=True)
    is_read = Column(Boolean, nullable=False, default=False, index=True)
    read_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    recipient = relationship("User")
    issue = relationship("Issue")
