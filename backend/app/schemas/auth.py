import re
from pydantic import BaseModel, field_validator
from typing import Optional
from datetime import datetime

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
PRIVILEGED_PROVISIONABLE_ROLES = {"TEACHER", "HOD", "SUPERVISOR", "TECHNICIAN", "ADMIN"}
VALID_SERVICE_TRADES = {
    "CIVIL_CARPENTRY",
    "PLUMBING",
    "ELECTRICAL",
    "IT",
    "SANITATION",
    "CLINICAL_EQUIPMENT",
    "GENERAL",
}
_LOCAL_PART_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_and_validate_email(value: str) -> str:
    """Trim, lowercase, and strictly validate email format without external dependencies."""
    if not isinstance(value, str):
        raise ValueError("Email must be a valid string")
    cleaned = value.strip().lower()
    if not cleaned or len(cleaned) > 120 or any(ch.isspace() for ch in cleaned):
        raise ValueError("Invalid email address")

    local, sep, domain = cleaned.partition("@")
    if sep != "@" or "@" in domain or not local or not domain or len(local) > 64:
        raise ValueError("Invalid email address")
    if local.startswith(".") or local.endswith(".") or ".." in local or ".." in domain:
        raise ValueError("Invalid email address")
    if not _LOCAL_PART_RE.match(local):
        raise ValueError("Invalid email address")

    labels = domain.split(".")
    if len(labels) < 2 or len(labels[-1]) < 2:
        raise ValueError("Invalid email domain")
    if not all(_DOMAIN_LABEL_RE.match(label) for label in labels):
        raise ValueError("Invalid email domain")
    if not (labels[-1].isalpha() or labels[-1].startswith("xn--")):
        raise ValueError("Invalid email top-level domain")
    return cleaned


def validate_password_policy(value: str) -> str:
    """Enforce non-blank server-side minimum/maximum password length."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Password cannot be empty or whitespace")
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long")
    if len(value) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long")
    return value


class _UserCredentialFields(BaseModel):
    """Shared validated credential and profile input fields for registration and admin provisioning."""

    full_name: str
    email: str
    password: str
    academic_department_id: Optional[int] = None
    trade_specialty: Optional[str] = None
    designation: Optional[str] = None
    phone_number: Optional[str] = None

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        cleaned = value.strip() if isinstance(value, str) else ""
        if not cleaned:
            raise ValueError("Full name is required")
        if len(cleaned) > 100:
            raise ValueError("Full name must be at most 100 characters")
        return cleaned

    @field_validator("academic_department_id", mode="before")
    @classmethod
    def validate_academic_department_id(cls, value):
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("academic_department_id must be a positive integer")
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("academic_department_id must be a positive integer") from exc
        if parsed <= 0 or (isinstance(value, str) and not value.strip().isdigit()):
            raise ValueError("academic_department_id must be a positive integer")
        return parsed

    @field_validator("phone_number")
    @classmethod
    def validate_phone_number(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 20:
            raise ValueError("Phone number must be at most 20 characters")
        return cleaned

    @field_validator("designation")
    @classmethod
    def validate_designation(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 100:
            raise ValueError("Designation must be at most 100 characters")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_and_validate_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_password_policy(value)


from pydantic import ConfigDict, Field
from .validators import validate_non_empty_text


class UserRegister(_UserCredentialFields):
    model_config = ConfigDict(extra="forbid")

    role: str = "STUDENT"  # STUDENT, TEACHER, HOD, SUPERVISOR, TECHNICIAN, ADMIN


class AdminUserCreate(_UserCredentialFields):
    model_config = ConfigDict(extra="forbid")

    role: str

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        normalized = value.strip().upper() if isinstance(value, str) else ""
        if normalized not in PRIVILEGED_PROVISIONABLE_ROLES:
            raise ValueError(
                f"Role '{normalized or value}' cannot be provisioned via admin endpoint. "
                f"Allowed roles: {sorted(PRIVILEGED_PROVISIONABLE_ROLES)}"
            )
        return normalized

class UserLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str = Field(..., min_length=1, max_length=256)

    @field_validator("email")
    @classmethod
    def validate_login_email(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="email", min_length=1, max_length=254)


class DemoLoginRequest(BaseModel):
    """Strict local-demo role selector; rejects arbitrary emails, user IDs, roles, and extra fields."""

    model_config = ConfigDict(extra="forbid")

    role_key: str

    @field_validator("role_key")
    @classmethod
    def validate_role_key(cls, value: str) -> str:
        cleaned = value.strip().lower() if isinstance(value, str) else ""
        if not cleaned or len(cleaned) > 32:
            raise ValueError("A valid demo role_key is required")
        return cleaned

class SessionResponse(BaseModel):
    """Browser login/registration response carrying display profile and CSRF token without raw JWT exposure."""

    authenticated: bool = True
    csrf_token: str
    user_id: int
    full_name: str
    email: str
    role: str
    academic_department_id: Optional[int]
    academic_department_name: Optional[str] = None
    trade_specialty: Optional[str] = None


class TokenResponse(BaseModel):
    """Non-browser API token response."""

    access_token: str
    token_type: str = "bearer"
    user_id: int
    full_name: str
    email: str
    role: str
    academic_department_id: Optional[int]
    academic_department_name: Optional[str] = None
    trade_specialty: Optional[str] = None

class UserProfileUpdate(BaseModel):
    """Permitted self-service profile updates. Role, department, email, and permissions are strictly forbidden."""

    model_config = ConfigDict(extra="forbid")

    full_name: Optional[str] = None
    designation: Optional[str] = None
    phone_number: Optional[str] = None

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip() if isinstance(value, str) else ""
        if not cleaned:
            raise ValueError("Full name cannot be empty")
        if len(cleaned) > 100:
            raise ValueError("Full name must be at most 100 characters")
        return cleaned

    @field_validator("phone_number")
    @classmethod
    def validate_phone_number(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 20:
            raise ValueError("Phone number must be at most 20 characters")
        return cleaned

    @field_validator("designation")
    @classmethod
    def validate_designation(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if len(cleaned) > 100:
            raise ValueError("Designation must be at most 100 characters")
        return cleaned


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return validate_password_policy(value)


class UserOut(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    trade_specialty: Optional[str] = None
    academic_department_id: Optional[int] = None
    academic_department_name: Optional[str] = None
    designation: Optional[str] = None
    phone_number: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True
