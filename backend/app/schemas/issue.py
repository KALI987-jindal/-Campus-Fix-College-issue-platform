import re
from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
from datetime import datetime

from pydantic import ConfigDict, Field, field_validator
from .auth import VALID_SERVICE_TRADES
from .validators import (
    reject_bool_value,
    validate_broadcast_scope,
    validate_non_empty_text,
    validate_optional_text,
    validate_upper_choice,
)

VALID_ISSUE_STATUSES = {"SUBMITTED", "ASSIGNED", "IN_PROGRESS", "RESOLVED", "CLOSED", "REOPENED"}
VALID_ISSUE_SCOPES = {"DEPARTMENT_ONLY", "CAMPUS_WIDE", "FACULTY_ROOM"}
VALID_ISSUE_PRIORITIES = {"LOW", "MEDIUM", "HIGH", "CRITICAL", "LECTURE_CRITICAL"}
VALID_VERIFY_ACTIONS = {"ACCEPT", "REOPEN"}
VALID_PROOF_PHOTO_TYPES = {"BEFORE_WORK", "AFTER_FIX"}
UPLOAD_IMAGE_URL_RE = re.compile(r"^/uploads/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$", re.IGNORECASE)


def validate_proof_photo_type(value: Optional[str]) -> str:
    """Normalize and validate proof photo_type strictly against BEFORE_WORK or AFTER_FIX."""
    if not isinstance(value, str):
        raise ValueError(
            f"Invalid photo_type. Allowed values: {sorted(VALID_PROOF_PHOTO_TYPES)}"
        )
    normalized = value.strip().upper()
    if normalized not in VALID_PROOF_PHOTO_TYPES:
        raise ValueError(
            f"Invalid photo_type '{value}'. Allowed values: {sorted(VALID_PROOF_PHOTO_TYPES)}"
        )
    return normalized


def validate_upload_image_url(value: Optional[str]) -> Optional[str]:
    """Allow only safe application-served /uploads/<filename>.(jpg|jpeg|png|webp) paths."""
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    if not UPLOAD_IMAGE_URL_RE.match(trimmed):
        raise ValueError(
            "Invalid image URL: must be a valid /uploads/<filename>.(jpg|jpeg|png|webp) path"
        )
    return trimmed

class CommentOut(BaseModel):
    id: int
    user_id: int
    user_name: Optional[str] = None
    user_role: Optional[str] = None
    message: str
    is_staff_only_note: bool
    created_at: datetime

    class Config:
        from_attributes = True

class CommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    is_staff_only_note: bool = False

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="message", min_length=1, max_length=2000)

class ProofPhotoOut(BaseModel):
    id: int
    photo_url: str
    photo_type: str
    uploaded_by_user_id: int
    uploaded_at: datetime

    class Config:
        from_attributes = True

class IssueCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    description: str
    scope: str = "DEPARTMENT_ONLY"  # DEPARTMENT_ONLY, CAMPUS_WIDE, FACULTY_ROOM
    academic_department_id: int = Field(..., gt=0)
    service_trade: str = "GENERAL"  # CIVIL_CARPENTRY, PLUMBING, ELECTRICAL, IT, SANITATION, CLINICAL_EQUIPMENT, GENERAL
    priority: str = "MEDIUM"       # LOW, MEDIUM, HIGH, CRITICAL, LECTURE_CRITICAL
    location_room_or_block: str
    teacher_availability_slot: Optional[str] = None
    image_url: Optional[str] = None
    is_anonymous: bool = False

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="title", min_length=1, max_length=150)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="description", min_length=1, max_length=5000)

    @field_validator("scope")
    @classmethod
    def validate_scope(cls, value: str) -> str:
        return validate_upper_choice(value, VALID_ISSUE_SCOPES, field_name="scope")

    @field_validator("academic_department_id", mode="before")
    @classmethod
    def reject_bool_department_id(cls, value):
        return reject_bool_value(value, field_name="academic_department_id")

    @field_validator("service_trade")
    @classmethod
    def validate_service_trade(cls, value: str) -> str:
        return validate_upper_choice(value, VALID_SERVICE_TRADES, field_name="service_trade")

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, value: str) -> str:
        return validate_upper_choice(value, VALID_ISSUE_PRIORITIES, field_name="priority")

    @field_validator("location_room_or_block")
    @classmethod
    def validate_location(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="location_room_or_block", min_length=1, max_length=120)

    @field_validator("teacher_availability_slot")
    @classmethod
    def validate_availability_slot(cls, value: Optional[str]) -> Optional[str]:
        return validate_optional_text(value, field_name="teacher_availability_slot", max_length=100)

    @field_validator("image_url")
    @classmethod
    def validate_image_url(cls, value: Optional[str]) -> Optional[str]:
        return validate_upload_image_url(value)

class IssueStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str  # SUBMITTED, ASSIGNED, IN_PROGRESS, RESOLVED, CLOSED, REOPENED
    resolution_note: Optional[str] = None
    resolution_proof_url: Optional[str] = None

    @field_validator("resolution_note")
    @classmethod
    def validate_resolution_note(cls, value: Optional[str]) -> Optional[str]:
        return validate_optional_text(value, field_name="resolution_note", max_length=2000)

    @field_validator("status")
    @classmethod
    def validate_status(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in VALID_ISSUE_STATUSES:
            raise ValueError(
                f"Invalid status '{value}'. Allowed values: {sorted(VALID_ISSUE_STATUSES)}"
            )
        return normalized

    @field_validator("resolution_proof_url")
    @classmethod
    def validate_resolution_proof_url(cls, value: Optional[str]) -> Optional[str]:
        return validate_upload_image_url(value)

class IssueAssign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assigned_technician_id: int = Field(..., gt=0)

    @field_validator("assigned_technician_id", mode="before")
    @classmethod
    def reject_bool_technician_id(cls, value):
        return reject_bool_value(value, field_name="assigned_technician_id")


class IssueVerify(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str  # ACCEPT or REOPEN
    star_rating: Optional[int] = Field(default=None, ge=1, le=5)
    feedback_comment: Optional[str] = None

    @field_validator("action")
    @classmethod
    def validate_action(cls, value: str) -> str:
        return validate_upper_choice(value, VALID_VERIFY_ACTIONS, field_name="action")

    @field_validator("star_rating", mode="before")
    @classmethod
    def reject_bool_rating(cls, value):
        return reject_bool_value(value, field_name="star_rating")

    @field_validator("feedback_comment")
    @classmethod
    def validate_feedback_comment(cls, value: Optional[str]) -> Optional[str]:
        return validate_optional_text(value, field_name="feedback_comment", max_length=2000)

class IssueOut(BaseModel):
    id: int
    title: str
    description: str
    scope: str
    academic_department_id: int
    academic_department_name: Optional[str] = None
    service_trade: str
    priority: str
    status: str
    reported_by_user_id: int
    reported_by_name: Optional[str] = None
    reported_by_role: Optional[str] = None
    assigned_technician_id: Optional[int] = None
    assigned_technician_name: Optional[str] = None
    supervisor_id: Optional[int] = None
    location_room_or_block: str
    teacher_availability_slot: Optional[str] = None
    image_url: Optional[str] = None
    resolution_proof_url: Optional[str] = None
    resolution_note: Optional[str] = None
    upvotes_count: int
    is_anonymous: bool
    is_faculty_private: bool
    sla_deadline: Optional[datetime] = None
    is_sla_breached: bool
    star_rating: Optional[int] = None
    feedback_comment: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    user_has_upvoted: Optional[bool] = False
    comments: Optional[List[CommentOut]] = []
    proof_photos: Optional[List[ProofPhotoOut]] = []

    class Config:
        from_attributes = True

class BroadcastNoticeOut(BaseModel):
    id: int
    title: str
    message: str
    scope: str
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True

class BroadcastNoticeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    message: str
    scope: str = "CAMPUS_WIDE"

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="title", min_length=1, max_length=150)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="message", min_length=1, max_length=5000)

    @field_validator("scope")
    @classmethod
    def validate_scope(cls, value: str) -> str:
        return validate_broadcast_scope(value)


class BroadcastNoticeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = None
    message: Optional[str] = None
    scope: Optional[str] = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_non_empty_text(value, field_name="title", min_length=1, max_length=150)

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_non_empty_text(value, field_name="message", min_length=1, max_length=5000)

    @field_validator("scope")
    @classmethod
    def validate_scope(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_broadcast_scope(value)
