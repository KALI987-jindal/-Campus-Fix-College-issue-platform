from pydantic import BaseModel
from typing import Optional

class DepartmentOut(BaseModel):
    id: int
    name: str
    code: str
    building_name: str
    description: Optional[str] = None

    class Config:
        from_attributes = True

from pydantic import ConfigDict, field_validator
from .validators import validate_non_empty_text, validate_optional_text

class DepartmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    code: str
    building_name: str
    description: Optional[str] = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="name", min_length=1, max_length=100)

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="code", min_length=1, max_length=20).upper()

    @field_validator("building_name")
    @classmethod
    def validate_building_name(cls, value: str) -> str:
        return validate_non_empty_text(value, field_name="building_name", min_length=1, max_length=100)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: Optional[str]) -> Optional[str]:
        return validate_optional_text(value, field_name="description", max_length=255)
