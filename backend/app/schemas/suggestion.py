from pydantic import BaseModel, ConfigDict, field_validator
from typing import Optional
from datetime import datetime
from .validators import (
    validate_non_empty_text,
    validate_optional_text,
    validate_upper_choice,
)

VALID_SUGGESTION_CATEGORIES = {
    "ACADEMIC",
    "ACADEMICS",
    "INFRASTRUCTURE",
    "CANTEEN",
    "CANTEEN_FOOD",
    "HOSTEL",
    "TRANSIT",
    "SPORTS",
    "SPORTS_RECREATION",
    "GENERAL",
}
VALID_SUGGESTION_STATUSES = {"UNDER_REVIEW", "ACCEPTED", "IN_PROGRESS", "DECLINED"}


class SuggestionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    description: str
    category: str = "GENERAL"
    is_anonymous: bool = False

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="title", min_length=1, max_length=150)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="description", min_length=1, max_length=5000)

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str) -> str:
        return validate_upper_choice(value, VALID_SUGGESTION_CATEGORIES, field_name="category")


class SuggestionStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str  # UNDER_REVIEW, ACCEPTED, IN_PROGRESS, DECLINED
    admin_response: Optional[str] = None

    @field_validator("status")
    @classmethod
    def validate_status(cls, value: str) -> str:
        return validate_upper_choice(value, VALID_SUGGESTION_STATUSES, field_name="status")

    @field_validator("admin_response")
    @classmethod
    def validate_admin_response(cls, value: Optional[str]) -> Optional[str]:
        return validate_optional_text(value, field_name="admin_response", max_length=2000)

class SuggestionOut(BaseModel):
    id: int
    title: str
    description: str
    category: str
    submitted_by_user_id: int
    submitted_by_name: Optional[str] = None
    is_anonymous: bool
    upvotes_count: int
    status: str
    admin_response: Optional[str] = None
    created_at: datetime
    user_has_upvoted: Optional[bool] = False

    class Config:
        from_attributes = True
