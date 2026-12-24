"""Shared Pydantic field validation helpers for CampusFix request schemas."""

import re
from typing import Any, Optional

SCOPE_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{2,50}$")


def reject_bool_value(value: Any, *, field_name: str) -> Any:
    """Reject JSON booleans before Pydantic coerces bool to int."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not a boolean")
    return value


def validate_non_empty_text(
    value: str,
    *,
    field_name: str,
    min_length: int = 1,
    max_length: int,
) -> str:
    """Strip outer whitespace and enforce non-empty min/max length bounds."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    if len(value) > max_length * 2:
        raise ValueError(f"{field_name} exceeds maximum allowed length")
    cleaned = value.strip()
    if len(cleaned) < min_length:
        if min_length == 1:
            raise ValueError(f"{field_name} must not be blank")
        raise ValueError(f"{field_name} must be at least {min_length} characters")
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} must not exceed {max_length} characters")
    return cleaned


def validate_optional_text(
    value: Optional[str],
    *,
    field_name: str,
    max_length: int,
) -> Optional[str]:
    """Normalize optional text: None/whitespace becomes None; non-empty enforces max_length."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    if len(value) > max_length * 2:
        raise ValueError(f"{field_name} exceeds maximum allowed length")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} must not exceed {max_length} characters")
    return cleaned


def validate_upper_choice(
    value: str,
    allowed: set[str],
    *,
    field_name: str,
) -> str:
    """Normalize a string choice and verify membership in an allowed uppercase set."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    normalized = value.strip().upper()
    if not normalized or normalized not in allowed:
        raise ValueError(f"Invalid {field_name} '{value}'. Allowed values: {sorted(allowed)}")
    return normalized


def validate_broadcast_scope(value: str) -> str:
    """Validate broadcast notice scope ('CAMPUS_WIDE' or a 2-50 char department code)."""
    if not isinstance(value, str):
        raise ValueError("scope must be a string")
    normalized = value.strip().upper()
    if not SCOPE_CODE_RE.match(normalized):
        raise ValueError("scope must be 'CAMPUS_WIDE' or a 2-50 character department code")
    return normalized
