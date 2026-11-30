"""Shared Pydantic base classes and pagination models."""

from enum import StrEnum

from pydantic import BaseModel as _PydanticBaseModel
from pydantic import ConfigDict, Field


class BaseModel(_PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class ExtendedStrEnum(StrEnum):
    @classmethod
    def values(cls) -> list[str]:
        return [m.value for m in cls]


class PageRequest(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class PaginationResponse(BaseModel):
    current_page: int
    page_size: int
    total_count: int
    total_pages: int
    has_next: bool
    has_prev: bool

    @classmethod
    def build(cls, page: int, page_size: int, total_count: int) -> "PaginationResponse":
        total_pages = (total_count + page_size - 1) // page_size if total_count else 0
        return cls(
            current_page=page,
            page_size=page_size,
            total_count=total_count,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_prev=page > 1,
        )
